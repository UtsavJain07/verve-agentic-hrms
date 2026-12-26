"""Blind mode in the prompts: no screening request of a blind job says who the applicant is.

HR turns blind screening on for the seeded Senior Backend Engineer opening and screens it through
a gateway that keeps every call it sends. Each screening request is searched for the applicants'
names, emails, phones, links and the institutions their parses found, and for the gendered words
redaction replaces. The parse and the guard read the resume as it is: they are not screenings.
"""

import re
from collections.abc import Callable
from dataclasses import replace
from typing import Final

import httpx

from testkit.databases import Database
from testkit.jobs import Jobs
from testkit.screening import (
    approve_rubric,
    backend_job,
    capturing_gateway,
    identifying,
    leaks,
    request_screening,
    requested_event,
    set_blind,
)
from verve.ai.recruiting.blind import GENDERED_NOUNS, OBJECT_OR_POSSESSIVE, PRONOUNS
from verve.ai.recruiting.screen import SCREEN_PROMPT
from verve.modules.identity.schemas import Persona
from verve.modules.recruiting import screening

type SignIn = Callable[[Persona], dict[str, str]]

NOUNS: Final = [word for words in GENDERED_NOUNS.values() for word in words]
GENDERED: Final = re.compile(
    r"(?<!\w)(" + "|".join([*PRONOUNS, OBJECT_OR_POSSESSIVE, *NOUNS]) + r")(?!\w)", re.IGNORECASE
)


async def test_no_screening_request_of_a_blind_job_identifies_the_applicant(
    api: httpx.AsyncClient, as_: SignIn, company: Database, jobs: Jobs
) -> None:
    meera, job = as_(Persona.MEERA), backend_job(company.owner_url)
    await approve_rubric(api, meera, as_(Persona.ROHAN), job)
    await set_blind(api, meera, job, blind=True)
    requested = await request_screening(api, meera, job)
    assert requested.status_code == 202, requested.text
    gateway, chat = capturing_gateway()

    try:
        await screening.run_batch(
            replace(jobs.deps, gateway=gateway),
            requested_event(company.owner_url, requested.json()["id"]),
        )
    finally:
        await gateway.aclose()
    sent = [
        "\n".join(message.content for message in call.messages)
        for call in chat.calls
        if call.request.prompt.id == SCREEN_PROMPT
    ]
    details = identifying(company.owner_url, job)

    assert len(sent) == requested.json()["total"]
    assert details["name"], details
    assert details["email"], details
    assert details["institution"], details
    for request in sent:
        assert leaks(request, details) == []
        assert GENDERED.findall(request) == []


async def test_a_job_that_is_not_blind_sends_the_resume_as_it_is(
    api: httpx.AsyncClient, as_: SignIn, company: Database, jobs: Jobs
) -> None:
    meera, job = as_(Persona.MEERA), backend_job(company.owner_url)
    await approve_rubric(api, meera, as_(Persona.ROHAN), job)
    requested = await request_screening(api, meera, job)
    gateway, chat = capturing_gateway()

    try:
        await screening.run_batch(
            replace(jobs.deps, gateway=gateway),
            requested_event(company.owner_url, requested.json()["id"]),
        )
    finally:
        await gateway.aclose()
    sent = "\n".join(
        message.content
        for call in chat.calls
        if call.request.prompt.id == SCREEN_PROMPT
        for message in call.messages
    )

    # The control: the search finds the applicants when nothing hides them.
    assert leaks(sent, identifying(company.owner_url, job))
