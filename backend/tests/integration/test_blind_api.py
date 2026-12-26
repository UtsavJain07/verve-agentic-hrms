"""Blind mode through the API: a blind job's screenings name nobody, and link no resume file.

HR turns blind screening on for the seeded Senior Backend Engineer opening and screens it. The
JSON of the ranking and of every screening is searched for what identifies the applicants: the
names, emails, phones and links of their records and of their resumes' contacts, and the
institutions the parse found. Turned off again, the names come back.
"""

import json
import re
from collections.abc import Callable
from typing import Final

import httpx

from testkit.databases import Database
from testkit.jobs import Jobs
from testkit.recruiting import RECRUITING
from testkit.screening import (
    APPLICANTS,
    approve_rubric,
    backend_job,
    identifying,
    leaks,
    ranking,
    screen,
    set_blind,
    small_job,
)
from verve.core.security import Principal
from verve.modules.identity.schemas import Persona

type SignIn = Callable[[Persona], dict[str, str]]

LABEL: Final = re.compile(r"^Candidate \d{2}$")


async def test_a_blind_jobs_screenings_name_nobody(
    api: httpx.AsyncClient, as_: SignIn, company: Database, jobs: Jobs
) -> None:
    meera, job = as_(Persona.MEERA), backend_job(company.owner_url)
    await approve_rubric(api, meera, as_(Persona.ROHAN), job)
    await set_blind(api, meera, job, blind=True)

    batch = await screen(api, meera, jobs, job)
    listed = await api.get(f"{RECRUITING}/requisitions/{job}/screenings", headers=meera)
    shown = [
        await api.get(f"{RECRUITING}/screenings/{item['id']}", headers=meera)
        for item in listed.json()["items"]
    ]
    details = identifying(company.owner_url, job)

    assert batch["blind"] is True
    assert details["name"], details
    assert details["email"], details
    assert details["institution"], details
    # The items, not the batch: who asked for it is HR, named as ever.
    assert leaks(json.dumps(listed.json()["items"]), details) == []
    labels = [item["candidate"] for item in listed.json()["items"]]
    assert all(LABEL.match(label) for label in labels)
    assert len(set(labels)) == len(labels)
    for response in shown:
        assert response.status_code == 200, response.text
        assert leaks(response.text, details) == []
        body = response.json()
        assert body["blind"] is True
        assert body["resume_id"] is None
        assert body["screened_text_matches"] is True
        assert LABEL.match(body["candidate"])


async def test_turning_blind_mode_off_shows_the_names_again(
    api: httpx.AsyncClient, as_: SignIn, company: Database, jobs: Jobs
) -> None:
    meera, job = as_(Persona.MEERA), backend_job(company.owner_url)
    await approve_rubric(api, meera, as_(Persona.ROHAN), job)
    await set_blind(api, meera, job, blind=True)
    await screen(api, meera, jobs, job)

    await set_blind(api, meera, job, blind=False)
    listed = await ranking(api, meera, job)

    assert listed["blind"] is False
    assert not any(LABEL.match(item["candidate"]) for item in listed["items"])
    assert leaks(json.dumps(listed["items"]), identifying(company.owner_url, job))


async def test_a_screening_made_before_the_job_turned_blind_is_covered_when_read(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    jobs: Jobs,
    people: dict[Persona, Principal],
) -> None:
    meera = as_(Persona.MEERA)
    arjun = people[Persona.ARJUN]
    assert arjun.employee_id is not None
    job, applications = small_job(
        company.owner_url,
        hiring_manager_id=arjun.employee_id,
        created_by=people[Persona.MEERA].user_id,
    )
    await approve_rubric(api, meera, as_(Persona.ROHAN), job)
    await screen(api, meera, jobs, job)

    await set_blind(api, meera, job, blind=True)
    response = await api.get(
        f"{RECRUITING}/applications/{applications[0]}/screening", headers=as_(Persona.ARJUN)
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["blind"], body["candidate"], body["resume_id"]) == (False, "Candidate 01", None)
    assert body["screened_text_matches"] is True
    assert leaks(response.text, identifying(company.owner_url, job)) == []
    for name in APPLICANTS[0]:
        assert name not in body["screened_text"]
    quotes = [quote for c in body["criteria"] for quote in c["evidence"]]
    assert quotes
    assert {(quote["span_start"], quote["span_end"]) for quote in quotes} == {(None, None)}
