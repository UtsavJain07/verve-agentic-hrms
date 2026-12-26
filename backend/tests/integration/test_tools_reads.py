"""The assistant's read tools on the seeded company, for each kind of person.

Priya (an employee), a seeded Pune employee, Arjun (Priya's manager), Meera (HR) and Kabir (an
admin) each bind the tools their permissions allow, and every bound read answers them with
compact text and no ids. Reads run as the asker: someone else's private data is "not found",
in the same words as a missing record; the public directory answers everyone; a name that fits
several people lists at most five of them and picks none.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Final

import pytest

from testkit.databases import Database, Roles, copy_database, drop_database, fetch_all
from testkit.rls import persona_principals
from testkit.tools import pune_employee, tool_context, tool_sessions
from verve.ai.tools import REGISTRY, Effect, Specialist, ToolErrorKind, ToolResult, call_tool
from verve.core.security import Principal
from verve.modules.identity.schemas import Persona

UUID: Final = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
EMPLOYEE_CODE: Final = re.compile(r"^EMP-\d{4,}$")
WHO: Final = ("priya", "pune", "arjun", "meera", "kabir")
# What an employee does not bind: team views, approvals, recruiting's openings and screenings,
# and Ask your data.
NOT_FOR_EMPLOYEES: Final = frozenset(
    {
        "team_calendar",
        "team_board",
        "list_my_approvals",
        "get_impact_brief",
        "decide_approval",
        "list_requisitions",
        "get_pipeline",
        "list_screenings",
        "get_screening",
        "ask_data",
        "get_dashboard",
    }
)
# Reads with tests of their own, on data they set up: screenings (test_screening_tools) and Ask
# your data, which calls a model (test_analytics_copilot).
TESTED_APART: Final = frozenset({"list_screenings", "get_screening", "ask_data", "get_dashboard"})
# Priya's pending casual leave, waiting for Arjun; Harrison's, waiting for Arjun too.
PRIYA_PENDING: Final = "LV-0154"
HARRISON_PENDING: Final = "LV-0145"
WEEKS: Final = {"start_date": "2026-10-26", "end_date": "2026-11-06"}
COMMON_ARGS: Final[dict[str, dict[str, Any]]] = {
    "find_people": {"query": "Nair"},
    "get_person": {"person": "me"},
    "list_announcements": {"limit": 3},
    "who_is_out": WEEKS,
    "team_calendar": WEEKS,
    "preview_leave": {"leave_type": "CL", "start_date": "2026-10-29", "end_date": "2026-10-30"},
    "get_attendance_month": {"month": "2026-10"},
    "search_policies": {"query": "How many casual leave days do I get in a year?"},
}
# The reads that name a record: each person names one they may see.
OWN_ARGS: Final[dict[str, dict[str, dict[str, Any]]]] = {
    "priya": {"get_leave_request": {"request": PRIYA_PENDING}},
    "arjun": {
        "get_leave_request": {"request": PRIYA_PENDING},
        "get_impact_brief": {"approval": PRIYA_PENDING},
        "get_pipeline": {"requisition": "Software Engineering Intern"},
    },
    "meera": {
        "get_leave_request": {"request": PRIYA_PENDING},
        "get_impact_brief": {"approval": "LV-0148"},
        "get_pipeline": {"requisition": "Product Analyst"},
    },
    "kabir": {
        "get_leave_request": {"request": PRIYA_PENDING},
        "get_impact_brief": {"approval": PRIYA_PENDING},
        "get_pipeline": {"requisition": "Product Analyst"},
    },
}


@dataclass(frozen=True, slots=True)
class Company:
    """The module's copy of the seeded company, read only.

    Attributes:
        database: The copy.
        people: The five people of the matrix, by short name.
    """

    database: Database
    people: dict[str, Principal]


@pytest.fixture(scope="module")
def shop(admin_url: str, roles: Roles, company_template: Database) -> Iterator[Company]:
    """A copy of the seeded company that the module's reads share."""
    copy = copy_database(admin_url, roles, company_template.name)
    personas = persona_principals(copy.owner_url)
    people = {
        "priya": personas[Persona.PRIYA],
        "pune": pune_employee(copy.owner_url),
        "arjun": personas[Persona.ARJUN],
        "meera": personas[Persona.MEERA],
        "kabir": personas[Persona.KABIR],
    }
    yield Company(copy, people)
    drop_database(admin_url, copy.name)


async def read(shop: Company, who: str, tool: str, args: dict[str, Any]) -> ToolResult:
    """Call one tool as one person of the matrix, in a run of their own."""
    async with tool_sessions(shop.database.app_url) as sessions:
        return await call_tool(tool_context(sessions, shop.people[who]), tool, args)


def bound(principal: Principal) -> set[str]:
    """The tools a person binds, over every specialist."""
    return {tool.name for s in Specialist for tool in REGISTRY.bind(principal, s)}


def titles_of(result: ToolResult) -> set[str]:
    """The titles of the policies a search returned passages from."""
    return {passage["title"] for passage in result.data["passages"]}


@pytest.mark.parametrize("who", WHO)
def test_each_person_binds_the_tools_their_role_allows(shop: Company, who: str) -> None:
    every = {tool.name for tool in REGISTRY.tools}
    expected = every - NOT_FOR_EMPLOYEES if who in {"priya", "pune"} else every

    assert len(every) == 34
    assert bound(shop.people[who]) == expected


@pytest.mark.parametrize("who", WHO)
async def test_every_bound_read_answers_with_compact_text_and_no_ids(
    shop: Company, who: str
) -> None:
    reads = sorted(
        tool.name
        for tool in REGISTRY.tools
        if tool.effect is Effect.READ and tool.name in bound(shop.people[who])
    )
    args = COMMON_ARGS | OWN_ARGS.get(who, {})
    failed: list[str] = []
    for name in reads:
        if name in {"get_leave_request", "get_impact_brief", "get_pipeline"} and name not in args:
            continue
        if name in TESTED_APART:
            continue
        result = await read(shop, who, name, args.get(name, {}))
        if not result.ok:
            failed.append(f"{name}: {result.text}")
            continue
        assert result.text.strip(), name
        assert not UUID.search(result.text), name
        assert result.facts, name
        assert all(EMPLOYEE_CODE.match(code) for code in result.named + result.private), name
        assert result.sensitive is (name in {"list_my_payslips", "explain_payslip"}), name

    assert failed == []


@pytest.mark.parametrize("who", ["priya", "pune"])
async def test_an_unbound_tool_is_not_permitted(shop: Company, who: str) -> None:
    result = await read(shop, who, "team_calendar", WEEKS)

    assert result.error is not None
    assert result.error.kind is ToolErrorKind.NOT_PERMITTED
    assert result.text == result.error.message == "You cannot use team_calendar."


@pytest.mark.parametrize(
    ("who", "tool", "args"),
    [
        ("priya", "get_leave_balances", {"person": "Arjun Mehta"}),
        ("priya", "get_attendance_month", {"person": "EMP-1010"}),
        ("priya", "get_leave_request", {"request": HARRISON_PENDING}),
        ("pune", "get_leave_request", {"request": PRIYA_PENDING}),
        ("pune", "get_leave_balances", {"person": "priya.nair@example.com"}),
        ("arjun", "get_leave_balances", {"person": "Meera Iyer"}),
        ("arjun", "get_impact_brief", {"approval": "LV-0148"}),
        ("priya", "explain_payslip", {"month": "2026-12"}),
        ("priya", "get_leave_request", {"request": "LV-9999"}),
    ],
)
async def test_what_the_asker_may_not_see_is_not_found(
    shop: Company, who: str, tool: str, args: dict[str, Any]
) -> None:
    result = await read(shop, who, tool, args)

    assert result.error is not None
    assert result.error.kind is ToolErrorKind.NOT_FOUND
    # The same words whether the record is missing or hidden.
    assert result.text == "Nothing matches that, or it is not visible to you."
    assert not result.data


async def test_a_manager_reads_the_private_data_of_their_reports(shop: Company) -> None:
    balances = await read(shop, "arjun", "get_leave_balances", {"person": "Priya Nair"})
    attendance = await read(shop, "arjun", "get_attendance_month", {"person": "EMP-1028"})

    assert balances.ok
    assert attendance.ok
    assert balances.private == attendance.private == ["EMP-1028"]
    assert "Priya Nair (EMP-1028) has" in balances.text


async def test_the_public_directory_answers_everyone(shop: Company) -> None:
    card = await read(shop, "pune", "get_person", {"person": "Priya Nair"})

    assert card.ok
    assert card.text.startswith("Priya Nair (EMP-1028): Software Engineer, Engineering")
    assert card.private == []
    assert "EMP-1028" in card.named


async def test_an_ambiguous_name_lists_the_people_it_fits_and_picks_none(shop: Company) -> None:
    result = await read(shop, "priya", "get_person", {"person": "Shanker"})

    assert result.error is not None
    assert result.error.kind is ToolErrorKind.AMBIGUOUS
    assert {candidate.code for candidate in result.error.candidates} == {"EMP-1061", "EMP-1138"}
    assert not result.data


async def test_a_name_that_fits_many_lists_at_most_five(shop: Company) -> None:
    result = await read(shop, "priya", "get_leave_balances", {"person": "A"})

    assert result.error is not None
    assert result.error.kind is ToolErrorKind.AMBIGUOUS
    assert len(result.error.candidates) == 5


async def test_payslips_are_always_the_askers_own(shop: Company) -> None:
    for who in ("meera", "kabir"):
        payslip = await read(shop, who, "explain_payslip", {})
        (own_code,) = fetch_all(
            shop.database.owner_url,
            "SELECT e.code FROM app.employees e WHERE e.id = %s",
            (shop.people[who].employee_id,),
        )[0]

        assert payslip.ok
        assert payslip.sensitive
        assert payslip.named == payslip.private == [own_code]


async def test_a_leave_reason_reaches_the_model_marked_as_data(shop: Company) -> None:
    result = await read(shop, "arjun", "get_leave_request", {"request": PRIYA_PENDING})

    reason = result.text.splitlines()[-1]
    assert reason.startswith('Reason: <data kind="leave_reason">')
    assert reason.endswith("</data>")


async def test_policy_passages_come_only_from_documents_the_asker_may_read(shop: Company) -> None:
    question = {"query": "Pune office guide: parking and the office address"}
    pune = await read(shop, "pune", "search_policies", question)
    priya = await read(shop, "priya", "search_policies", question)

    assert "Pune office guide" in titles_of(pune)
    assert "Pune office guide" not in titles_of(priya)
    for passage in pune.data["passages"]:
        assert passage["text"].startswith('<data kind="passage">')
