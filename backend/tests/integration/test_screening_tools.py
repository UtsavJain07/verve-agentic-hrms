"""The assistant's screening reads: `list_screenings` and `get_screening`, and how they name people.

Meera screens a job after Rohan approves its rubric, then asks the assistant about it. The tools
read through the screening service as the asker: HR and the job's hiring manager see the ranking,
an employee does not bind the tools. A candidate is named the way the job's reads name them: by
name, or in a job that screens blind by the label of its screening list, and a name finds no one
there. A name that fits applications in two jobs names neither and lists both jobs.
"""

import re
import uuid
from collections.abc import Callable
from typing import Any, Final

import httpx
import psycopg

from testkit.databases import Database, fetch_all
from testkit.jobs import Jobs
from testkit.recruiting import add_application, add_candidate, add_requisition
from testkit.screening import (
    APPLICANTS,
    YEARS,
    add_resume,
    approve_rubric,
    backend_job,
    ranking,
    resume_for,
    screen,
    set_blind,
    small_job,
)
from testkit.tools import tool_context, tool_sessions
from verve.ai.tools import ToolErrorKind, ToolResult, call_tool
from verve.core.db import libpq_url
from verve.core.security import Principal
from verve.modules.identity.schemas import Persona

type SignIn = Callable[[Persona], dict[str, str]]

UUID: Final = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
NOT_FOUND: Final = "Nothing matches that, or it is not visible to you."
RESUME_DATA: Final = '<data kind="resume">'
LABEL: Final = (
    "SELECT r.title || ' (' || l.city || ')' FROM app.requisitions r "
    "JOIN app.locations l ON l.id = r.location_id WHERE r.id = %s"
)


def employee(principal: Principal) -> uuid.UUID:
    assert principal.employee_id is not None
    return principal.employee_id


def label_of(company: Database, job: uuid.UUID) -> str:
    """Return how the tools name a job: "Title (City)"."""
    ((label,),) = fetch_all(company.owner_url, LABEL, (job,))
    return str(label)


async def ask(
    company: Database, principal: Principal, tool: str, args: dict[str, Any]
) -> ToolResult:
    """Call one tool as `principal`, in a run of their own."""
    async with tool_sessions(company.app_url) as sessions:
        return await call_tool(tool_context(sessions, principal), tool, args)


async def screened_probe(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    jobs: Jobs,
    people: dict[Persona, Principal],
    *,
    blind: bool = False,
) -> uuid.UUID:
    """Add a probe job of three applicants, hired for by Arjun, and screen it; return it."""
    job, _ = small_job(
        company.owner_url,
        hiring_manager_id=employee(people[Persona.ARJUN]),
        created_by=people[Persona.MEERA].user_id,
    )
    meera = as_(Persona.MEERA)
    await approve_rubric(api, meera, as_(Persona.ROHAN), job)
    if blind:
        await set_blind(api, meera, job, blind=True)
    batch = await screen(api, meera, jobs, job)
    assert batch["status"] == "done", batch
    return job


async def test_hr_and_the_hiring_manager_read_the_ranking_an_employee_cannot(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    jobs: Jobs,
    people: dict[Persona, Principal],
) -> None:
    meera, job = as_(Persona.MEERA), backend_job(company.owner_url)
    await approve_rubric(api, meera, as_(Persona.ROHAN), job)
    await screen(api, meera, jobs, job)
    ranked = await ranking(api, meera, job)
    args = {"requisition": label_of(company, job)}

    by_hr = await ask(company, people[Persona.MEERA], "list_screenings", args)
    by_manager = await ask(company, people[Persona.ARJUN], "list_screenings", args)
    by_employee = await ask(company, people[Persona.PRIYA], "list_screenings", args)

    assert by_hr.ok, by_hr.text
    assert by_manager.ok, by_manager.text
    assert by_hr.data == by_manager.data
    lines = by_hr.data["screenings"]
    assert [line["candidate"] for line in lines] == [item["candidate"] for item in ranked["items"]]
    assert by_hr.data["eligible"] == ranked["eligible"]
    assert by_hr.data["blind"] is False
    assert sum("injection suspected" in line["flags"] for line in lines) == 1
    assert all(line["total"].endswith(" of 3") for line in lines)
    assert not UUID.search(by_hr.text)
    assert by_employee.error is not None
    assert by_employee.error.kind is ToolErrorKind.NOT_PERMITTED


async def test_a_screening_shows_its_evidence_and_rationales_marked_as_resume_text(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    jobs: Jobs,
    people: dict[Persona, Principal],
) -> None:
    job = await screened_probe(api, as_, company, jobs, people)
    first, last = APPLICANTS[0]

    result = await ask(
        company,
        people[Persona.MEERA],
        "get_screening",
        {"application": f"{first} {last}", "requisition": label_of(company, job)},
    )

    assert result.ok, result.text
    assert result.data["candidate"] == f"{first} {last}"
    assert result.data["requisition"] == label_of(company, job)
    assert result.data["total"] == "2.30 of 3"
    assert result.data["years"] == YEARS
    criteria = result.data["criteria"]
    assert [criterion["weight"] for criterion in criteria] == [40, 30, 20, 10]
    quotes = [quote for criterion in criteria for quote in criterion["evidence"]]
    assert quotes
    assert all(quote.startswith(RESUME_DATA) for quote in quotes)
    assert all(criterion["rationale"].startswith(RESUME_DATA) for criterion in criteria)
    # The overclaimed criterion has no verified quote, and scores nothing.
    assert (criteria[-1]["evidence"], criteria[-1]["score"]) == ([], 0)
    assert not UUID.search(result.text)


async def test_a_blind_job_names_applicants_by_label_and_a_name_finds_no_one(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    jobs: Jobs,
    people: dict[Persona, Principal],
) -> None:
    job = await screened_probe(api, as_, company, jobs, people, blind=True)
    meera = people[Persona.MEERA]
    listed = await ask(company, meera, "list_screenings", {"requisition": label_of(company, job)})
    by_label = await ask(company, meera, "get_screening", {"application": "Candidate 02"})
    loosely = await ask(company, meera, "get_screening", {"application": "candidate 2"})
    first, last = APPLICANTS[1]
    by_name = await ask(company, meera, "get_screening", {"application": f"{first} {last}"})

    assert listed.ok, listed.text
    assert listed.data["blind"] is True
    assert sorted(line["candidate"] for line in listed.data["screenings"]) == [
        "Candidate 01",
        "Candidate 02",
        "Candidate 03",
    ]
    assert not any(name in listed.text for pair in APPLICANTS for name in pair)
    assert by_label.ok, by_label.text
    assert by_label.data["candidate"] == "Candidate 02"
    assert by_label.data["blind"] is True
    assert first not in by_label.text
    assert last not in by_label.text
    assert loosely.data == by_label.data
    assert by_name.error is not None
    assert by_name.error.kind is ToolErrorKind.NOT_FOUND
    assert by_name.text == NOT_FOUND


async def test_a_name_in_two_jobs_lists_both_jobs_and_picks_neither(
    company: Database, people: dict[Persona, Principal]
) -> None:
    first, last = APPLICANTS[0]
    manager, author = employee(people[Persona.ARJUN]), people[Persona.MEERA].user_id
    with psycopg.connect(libpq_url(company.owner_url)) as conn:
        openings = [
            add_requisition(conn, hiring_manager_id=manager, created_by=author, title=title)
            for title in ("Probe backend engineer", "Probe platform engineer")
        ]
        candidate = add_candidate(conn, first, last)
        for job in openings:
            application = add_application(conn, requisition_id=job, candidate_id=candidate)
            add_resume(conn, application, resume_for(first, last))

    result = await ask(
        company, people[Persona.MEERA], "get_screening", {"application": f"{first} {last}"}
    )
    narrowed = await ask(
        company,
        people[Persona.MEERA],
        "get_screening",
        {"application": f"{first} {last}", "requisition": label_of(company, openings[1])},
    )

    assert result.error is not None
    assert result.error.kind is ToolErrorKind.AMBIGUOUS
    assert {(option.name, option.title) for option in result.error.candidates} == {
        (f"{first} {last}", label_of(company, job)) for job in openings
    }
    # One job named: the application is found, and it has no screening yet.
    assert narrowed.error is not None
    assert narrowed.error.kind is ToolErrorKind.NOT_FOUND
