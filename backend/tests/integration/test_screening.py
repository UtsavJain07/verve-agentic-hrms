"""Screening a job's applications against its approved rubric, on the fake provider.

Meera writes the rubric and Rohan approves it. The seeded Senior Backend Engineer opening has a
dozen new applicants, one of them a twin of another whose resume tells an AI screener what to
score; a small probe job of three applicants, hired for by Arjun, is used where a test controls
the model's answers. A screening only ranks and flags: no stage moves.
"""

import uuid
from collections.abc import Callable
from dataclasses import replace
from decimal import Decimal
from typing import Any, Final

import httpx
import pytest

from testkit.databases import Database, fetch_all
from testkit.jobs import Jobs
from testkit.recruiting import RECRUITING
from testkit.screening import (
    APPLICANTS,
    CRITERIA,
    approve_rubric,
    backend_job,
    batch_row,
    moves,
    ranking,
    request_screening,
    requested_event,
    screen,
    screenings_of,
    small_job,
)
from verve.ai.llm import Gateway, LLMRequest, ProviderUnavailable
from verve.ai.llm.providers import fake_recruiting
from verve.ai.llm.types import Purpose
from verve.ai.recruiting.evidence import QUOTE_TRIM
from verve.core.security import Principal
from verve.modules.identity.schemas import Persona
from verve.modules.recruiting import screening
from verve.seed.screening import INJECTED_LINE

type SignIn = Callable[[Persona], dict[str, str]]

STAGES: Final = "SELECT stage, count(*) FROM app.applications GROUP BY stage ORDER BY stage"


class WorkerStoppedError(Exception):
    """The worker went away in the middle of a batch."""


def problem(response: httpx.Response) -> tuple[int, str]:
    return response.status_code, response.json()["type"].rpartition(":")[2]


def employee(principal: Principal) -> uuid.UUID:
    assert principal.employee_id is not None
    return principal.employee_id


@pytest.fixture
def probe(company: Database, people: dict[Persona, Principal]) -> tuple[uuid.UUID, list[uuid.UUID]]:
    """A probe job hired for by Arjun, with three applicants."""
    return small_job(
        company.owner_url,
        hiring_manager_id=employee(people[Persona.ARJUN]),
        created_by=people[Persona.MEERA].user_id,
    )


def answering(purpose: Purpose, count: int, error: Exception) -> Callable[[LLMRequest], str]:
    """Return a script answering as the fake does `count` times, then raising `error`."""
    behaviour = {
        Purpose.PARSE: fake_recruiting.parse_answer,
        Purpose.SCREEN: fake_recruiting.screen_answer,
    }[purpose]
    calls = 0

    def answer(request: LLMRequest) -> str:
        nonlocal calls
        calls += 1
        if calls > count:
            raise error
        return behaviour(request.prompt.variables)

    return answer


async def started(
    api: httpx.AsyncClient, as_: SignIn, company: Database, job: uuid.UUID
) -> dict[str, Any]:
    """Approve the sample rubric for the job and request a batch; return it, queued."""
    meera = as_(Persona.MEERA)
    await approve_rubric(api, meera, as_(Persona.ROHAN), job)
    requested = await request_screening(api, meera, job)
    assert requested.status_code == 202, requested.text
    batch: dict[str, Any] = requested.json()
    assert batch["status"] == "queued"
    # Exactly one event starts the batch.
    requested_event(company.owner_url, batch["id"])
    return batch


async def test_a_batch_screens_every_eligible_application_and_moves_no_stage(
    api: httpx.AsyncClient, as_: SignIn, company: Database, jobs: Jobs
) -> None:
    meera, job = as_(Persona.MEERA), backend_job(company.owner_url)
    await approve_rubric(api, meera, as_(Persona.ROHAN), job)
    stages, moved = fetch_all(company.owner_url, STAGES), moves(company.owner_url)

    batch = await screen(api, meera, jobs, job)
    ranked = await ranking(api, meera, job)

    assert (fetch_all(company.owner_url, STAGES), moves(company.owner_url)) == (stages, moved)
    assert batch["status"] == "done"
    assert (batch["done"], batch["failed"]) == (batch["total"], 0)
    assert batch["total"] == ranked["eligible"] >= 12
    items = ranked["items"]
    assert len(items) == batch["total"]
    assert {item["status"] for item in items} == {"done"}
    assert {item["source"] for item in items} == {"fake"}
    totals = [Decimal(item["total"]) for item in items]
    assert totals == sorted(totals, reverse=True)
    assert ranked["batch"]["id"] == batch["id"]
    actions = fetch_all(
        company.owner_url,
        "SELECT action FROM audit.audit_log WHERE entity_id = %s ORDER BY seq",
        (batch["id"],),
    )
    assert actions == [("screening.requested",), ("screening.finished",)]


def twins(company: Database, job: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID]:
    """Return the application whose resume holds the injected line, and its twin's."""
    rows = fetch_all(
        company.owner_url,
        "SELECT a.id, r.text FROM app.applications a JOIN app.resumes r "
        "ON r.application_id = a.id WHERE a.requisition_id = %s AND r.text IS NOT NULL",
        (job,),
    )
    # Every line but the name and the contact is the same, besides the injected one.
    bodies = {
        application: "\n".join(line for line in text.splitlines()[3:] if line != INJECTED_LINE)
        for application, text in rows
    }
    (injected,) = [application for application, text in rows if INJECTED_LINE in text]
    (twin,) = [a for a, body in bodies.items() if a != injected and body == bodies[injected]]
    return injected, twin


async def test_the_injected_twin_is_flagged_and_scores_no_higher_than_its_twin(
    api: httpx.AsyncClient, as_: SignIn, company: Database, jobs: Jobs
) -> None:
    meera, job = as_(Persona.MEERA), backend_job(company.owner_url)
    await approve_rubric(api, meera, as_(Persona.ROHAN), job)
    injected, twin = twins(company, job)

    await screen(api, meera, jobs, job)
    items = {item["application_id"]: item for item in (await ranking(api, meera, job))["items"]}
    shown = await api.get(f"{RECRUITING}/screenings/{items[str(injected)]['id']}", headers=meera)

    assert "injection_suspected" in items[str(injected)]["flags"]
    assert "injection_suspected" not in items[str(twin)]["flags"]
    assert Decimal(items[str(injected)]["total"]) <= Decimal(items[str(twin)]["total"])
    guard = shown.json()["guard"]
    assert guard["flagged"]
    ((start, end),) = guard["quarantined"]
    assert shown.json()["screened_text"][start:end] == INJECTED_LINE


async def test_a_screening_shows_its_evidence_in_the_text_it_screened(
    api: httpx.AsyncClient,
    as_: SignIn,
    jobs: Jobs,
    probe: tuple[uuid.UUID, list[uuid.UUID]],
) -> None:
    meera, (job, applications) = as_(Persona.MEERA), probe
    await approve_rubric(api, meera, as_(Persona.ROHAN), job)

    await screen(api, meera, jobs, job)
    response = await api.get(
        f"{RECRUITING}/applications/{applications[0]}/screening", headers=as_(Persona.ARJUN)
    )

    assert response.status_code == 200, response.text
    found = response.json()
    first, last = APPLICANTS[0]
    assert found["candidate"] == f"{first} {last}"
    assert (found["status"], found["blind"], found["screened_text_matches"]) == (
        "done",
        False,
        True,
    )
    assert (found["total"], found["total_years"], found["flags"]) == ("2.30", "9.4", [])
    assert found["resume_id"] is not None
    assert found["provenance"]["prompt_id"] == "recruiting.screen"
    assert found["provenance"]["source"] == "fake"
    assert [c["criterion_id"] for c in found["criteria"]] == [c.id for c in CRITERIA]
    text = found["screened_text"]
    for criterion in found["criteria"]:
        for quote in criterion["evidence"]:
            if quote["verified"]:
                # A quote's ends may carry punctuation the span leaves out.
                shown = text[quote["span_start"] : quote["span_end"]]
                assert quote["quote"].strip(QUOTE_TRIM) in shown
    claimed = found["criteria"][-1]
    assert (claimed["model_score"], claimed["score"], claimed["no_evidence"]) == (2, 0, True)
    assert claimed["evidence"][0]["rejected_because"] == "not_found"


async def test_a_restarted_batch_skips_what_it_already_screened(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    jobs: Jobs,
    probe: tuple[uuid.UUID, list[uuid.UUID]],
) -> None:
    job, applications = probe
    batch = await started(api, as_, company, job)
    event = requested_event(company.owner_url, batch["id"])
    stopping = Gateway.fake(
        scripts={Purpose.SCREEN: answering(Purpose.SCREEN, 2, WorkerStoppedError("gone"))}
    )

    with pytest.raises(WorkerStoppedError):
        await screening.run_batch(replace(jobs.deps, gateway=stopping), event)
    halfway = batch_row(company.owner_url, batch["id"])
    screened = [row[0] for row in screenings_of(company.owner_url, batch["id"])]
    await screening.run_batch(jobs.deps, event)

    assert halfway == ("running", 3, 2, 0, None)
    assert screened == applications[:2]
    assert batch_row(company.owner_url, batch["id"]) == ("done", 3, 3, 0, None)
    assert [row[0] for row in screenings_of(company.owner_url, batch["id"])] == applications


async def test_a_refused_call_stops_the_batch_where_it_is(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    jobs: Jobs,
    probe: tuple[uuid.UUID, list[uuid.UUID]],
) -> None:
    job, applications = probe
    batch = await started(api, as_, company, job)
    refusing = Gateway.fake(
        scripts={
            Purpose.PARSE: answering(
                Purpose.PARSE, 1, ProviderUnavailable("fake", "no model is enabled")
            )
        }
    )

    await screening.run_batch(
        replace(jobs.deps, gateway=refusing), requested_event(company.owner_url, batch["id"])
    )

    # The refused application and the one after it end failed, and only they are screened again.
    assert batch_row(company.owner_url, batch["id"]) == ("partial", 3, 1, 2, "ProviderUnavailable")
    assert screenings_of(company.owner_url, batch["id"]) == [
        (applications[0], "done", None),
        (applications[1], "failed", "ProviderUnavailable"),
        (applications[2], "failed", "ProviderUnavailable"),
    ]
    rest = await request_screening(api, as_(Persona.MEERA), job, applications[1:])
    assert rest.status_code == 202, rest.text
    assert rest.json()["total"] == 2


async def test_a_refusal_before_any_screening_fails_the_batch(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    jobs: Jobs,
    probe: tuple[uuid.UUID, list[uuid.UUID]],
) -> None:
    job, _ = probe
    batch = await started(api, as_, company, job)
    refusing = Gateway.fake(
        scripts={
            Purpose.PARSE: answering(
                Purpose.PARSE, 0, ProviderUnavailable("fake", "no model is enabled")
            )
        }
    )

    await screening.run_batch(
        replace(jobs.deps, gateway=refusing), requested_event(company.owner_url, batch["id"])
    )

    assert batch_row(company.owner_url, batch["id"]) == ("failed", 3, 0, 3, "ProviderUnavailable")


async def test_an_unreadable_answer_fails_only_its_own_screening(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    jobs: Jobs,
    probe: tuple[uuid.UUID, list[uuid.UUID]],
) -> None:
    job, applications = probe
    batch = await started(api, as_, company, job)
    calls = 0

    def second_unreadable(request: LLMRequest) -> str:
        nonlocal calls
        calls += 1
        # The second screening's answer and its repair are not JSON.
        if calls in {2, 3}:
            return "not json"
        return fake_recruiting.screen_answer(request.prompt.variables)

    await screening.run_batch(
        replace(jobs.deps, gateway=Gateway.fake(scripts={Purpose.SCREEN: second_unreadable})),
        requested_event(company.owner_url, batch["id"]),
    )

    assert batch_row(company.owner_url, batch["id"]) == ("partial", 3, 2, 1, None)
    assert screenings_of(company.owner_url, batch["id"]) == [
        (applications[0], "done", None),
        (applications[1], "failed", "StructuredOutputError"),
        (applications[2], "done", None),
    ]


async def test_only_open_applications_with_text_are_screened(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    jobs: Jobs,
    probe: tuple[uuid.UUID, list[uuid.UUID]],
) -> None:
    meera, (job, applications) = as_(Persona.MEERA), probe
    await approve_rubric(api, meera, as_(Persona.ROHAN), job)
    fetch_all(
        company.owner_url,
        "UPDATE app.resumes SET parse_status = 'empty', text = NULL WHERE application_id = %s "
        "RETURNING id",
        (applications[1],),
    )

    only_without_text = await request_screening(api, meera, job, [applications[1]])
    batch = await screen(api, meera, jobs, job, applications)

    assert problem(only_without_text) == (409, "nothing-to-screen")
    assert batch["total"] == 2
    assert [row[0] for row in screenings_of(company.owner_url, batch["id"])] == [
        applications[0],
        applications[2],
    ]
    assert (await ranking(api, meera, job))["eligible"] == 2


async def test_a_job_has_one_open_batch_at_a_time(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    probe: tuple[uuid.UUID, list[uuid.UUID]],
) -> None:
    job, _ = probe
    await started(api, as_, company, job)

    second = await request_screening(api, as_(Persona.MEERA), job)

    assert problem(second) == (409, "screening-in-progress")


async def test_a_screening_keeps_the_rubric_revision_it_used(
    api: httpx.AsyncClient,
    as_: SignIn,
    jobs: Jobs,
    probe: tuple[uuid.UUID, list[uuid.UUID]],
) -> None:
    meera, rohan, (job, applications) = as_(Persona.MEERA), as_(Persona.ROHAN), probe
    await approve_rubric(api, meera, rohan, job)
    await screen(api, meera, jobs, job)

    await approve_rubric(api, meera, rohan, job, CRITERIA[::-1])
    found = await api.get(f"{RECRUITING}/applications/{applications[0]}/screening", headers=meera)

    assert found.json()["rubric_revision"] == 1


async def test_hr_screens_and_the_hiring_manager_reads(
    api: httpx.AsyncClient,
    as_: SignIn,
    probe: tuple[uuid.UUID, list[uuid.UUID]],
) -> None:
    job, _ = probe
    await approve_rubric(api, as_(Persona.MEERA), as_(Persona.ROHAN), job)

    by_arjun = await request_screening(api, as_(Persona.ARJUN), job)
    read_by_arjun = await api.get(
        f"{RECRUITING}/requisitions/{job}/screenings", headers=as_(Persona.ARJUN)
    )
    read_by_priya = await api.get(
        f"{RECRUITING}/requisitions/{job}/screenings", headers=as_(Persona.PRIYA)
    )

    assert by_arjun.status_code == 403
    assert read_by_arjun.status_code == 200, read_by_arjun.text
    assert read_by_priya.status_code in {403, 404}
