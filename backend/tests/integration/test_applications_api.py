"""Candidates and applications through the API: adding, reading, the timeline and edits.

Job A is open and Arjun hires for it; job B is open and a second manager hires for it. Meera is
HR, Kabir the admin, and Priya an employee who sits on a panel. The frozen clock reads 10:00 in
Kolkata on Monday 26 October 2026.
"""

import uuid
from collections.abc import Callable
from typing import Final

import httpx
import psycopg
import pytest
from fastapi import FastAPI

from testkit import bearer
from testkit.databases import Database, fetch_all
from testkit.people import someone
from testkit.recruiting import (
    RECRUITING,
    a_grade,
    add_applicant,
    add_interview,
    add_requisition,
    if_match,
    move,
    offer_body,
    offer_step,
    schedule,
    score,
    template_id,
)
from testkit.rls import sessions_on
from verve.core.context import system_context
from verve.core.db import libpq_url, transaction
from verve.core.security import Principal
from verve.modules.events.models import DomainEvent
from verve.modules.identity.schemas import Persona
from verve.modules.notifications.messages import external_emails_for, messages_for
from verve.modules.recruiting.applications import CandidateIn, add_application
from verve.modules.recruiting.models import ApplicationSource

type SignIn = Callable[[Persona], dict[str, str]]

PROBLEM: Final = "urn:verve:problem:"
ADA: Final = "ada.probe@example.com"


def employee(principal: Principal) -> uuid.UUID:
    assert principal.employee_id is not None
    return principal.employee_id


@pytest.fixture
def jobs(company: Database, people: dict[Persona, Principal]) -> dict[str, uuid.UUID]:
    """Job A (Arjun's), job B (a second manager's), both open, and a draft and a held one."""
    arjun = people[Persona.ARJUN]
    other = someone(company.owner_url, "u.role = 'manager' AND e.id <> %s", (arjun.employee_id,))
    meera = people[Persona.MEERA].user_id
    with psycopg.connect(libpq_url(company.owner_url)) as conn:
        return {
            "a": add_requisition(conn, hiring_manager_id=employee(arjun), created_by=meera),
            "b": add_requisition(conn, hiring_manager_id=employee(other), created_by=meera),
            "draft": add_requisition(
                conn, hiring_manager_id=employee(arjun), created_by=meera, status="draft"
            ),
            "held": add_requisition(
                conn, hiring_manager_id=employee(arjun), created_by=meera, status="on_hold"
            ),
        }


@pytest.fixture
def other_manager(company: Database, people: dict[Persona, Principal]) -> Principal:
    return someone(
        company.owner_url, "u.role = 'manager' AND e.id <> %s", (people[Persona.ARJUN].employee_id,)
    )


async def test_hr_adds_an_application_and_a_candidate_is_known_by_email(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    jobs: dict[str, uuid.UUID],
    people: dict[Persona, Principal],
) -> None:
    first = await add_applicant(
        api,
        as_(Persona.MEERA),
        str(jobs["a"]),
        ADA,
        first_name="Ada",
        last_name="Probe",
        cover_note="Keen on platform work.",
    )
    second = await add_applicant(
        api, as_(Persona.KABIR), str(jobs["b"]), ADA.upper(), first_name="Adaline"
    )
    again = await add_applicant(api, as_(Persona.MEERA), str(jobs["a"]), ADA)

    assert first.status_code == 201, first.text
    added = first.json()
    assert first.headers["ETag"] == '"1"'
    assert (added["stage"], added["source"], added["cover_note"]) == (
        "applied",
        "sourced",
        "Keen on platform work.",
    )
    assert added["candidate"] | {"id": None} == {
        "id": None,
        "first_name": "Ada",
        "last_name": "Probe",
        "email": ADA,
        "location": None,
        "version": 1,
    }
    assert added["created_by"] == {"id": str(people[Persona.MEERA].user_id), "name": "Meera Iyer"}
    assert {move["stage"] for move in added["allowed_moves"]} == {
        "screening",
        "rejected",
        "withdrawn",
    }
    assert second.status_code == 201, second.text
    # An existing candidate is reused as they are.
    assert second.json()["candidate"] == added["candidate"]
    assert (again.status_code, again.json()["type"]) == (409, f"{PROBLEM}already-applied")
    assert fetch_all(
        company.owner_url,
        "SELECT action, entity_type FROM audit.audit_log WHERE entity_id IN (%s, %s) ORDER BY at",
        (added["id"], added["candidate"]["id"]),
    ) == [("candidate.created", "candidate"), ("application.created", "application")]
    assert fetch_all(
        company.owner_url,
        "SELECT from_stage, to_stage, moved_by FROM app.application_moves "
        "WHERE application_id = %s",
        (added["id"],),
    ) == [(None, "applied", people[Persona.MEERA].user_id)]


@pytest.mark.parametrize(
    ("job", "fields", "status", "problem"),
    [
        ("draft", {}, 409, "requisition-state"),
        ("held", {}, 409, "requisition-state"),
        ("a", {"referred_by": "01900000-0000-7000-8000-000000000001"}, 422, "validation-failed"),
        (
            "a",
            {"source": "referral", "referred_by": "01900000-0000-7000-8000-000000000001"},
            422,
            "validation-failed",
        ),
        ("a", {"source": "careers"}, 422, "validation-failed"),
    ],
)
async def test_an_application_is_added_only_to_an_open_job_with_a_real_referrer(
    api: httpx.AsyncClient,
    as_: SignIn,
    jobs: dict[str, uuid.UUID],
    job: str,
    fields: dict[str, str],
    status: int,
    problem: str,
) -> None:
    response = await add_applicant(api, as_(Persona.MEERA), str(jobs[job]), ADA, **fields)

    assert (response.status_code, response.json()["type"]) == (status, f"{PROBLEM}{problem}")


async def test_a_referral_names_the_employee_who_referred(
    api: httpx.AsyncClient,
    as_: SignIn,
    jobs: dict[str, uuid.UUID],
    people: dict[Persona, Principal],
) -> None:
    priya = people[Persona.PRIYA]

    response = await add_applicant(
        api,
        as_(Persona.MEERA),
        str(jobs["a"]),
        ADA,
        source="referral",
        referred_by=str(priya.employee_id),
    )

    assert response.status_code == 201, response.text
    assert (response.json()["referred_by"], response.json()["referrer_name"]) == (
        str(priya.employee_id),
        "Priya Nair",
    )


async def test_adding_needs_recruiting_manage_and_replays_its_idempotency_key(
    api: httpx.AsyncClient, as_: SignIn, company: Database, jobs: dict[str, uuid.UUID]
) -> None:
    key = {"Idempotency-Key": "add-ada"}

    by_manager = await add_applicant(api, as_(Persona.ARJUN), str(jobs["a"]), ADA)
    first = await api.post(
        f"{RECRUITING}/requisitions/{jobs['a']}/applications",
        data={"first_name": "Ada", "last_name": "Probe", "email": ADA, "source": "agency"},
        headers=as_(Persona.MEERA) | key,
    )
    replay = await api.post(
        f"{RECRUITING}/requisitions/{jobs['a']}/applications",
        data={"first_name": "Ada", "last_name": "Probe", "email": ADA, "source": "agency"},
        headers=as_(Persona.MEERA) | key,
    )
    other_body = await api.post(
        f"{RECRUITING}/requisitions/{jobs['a']}/applications",
        data={"first_name": "Ada", "last_name": "Probe", "email": ADA, "source": "sourced"},
        headers=as_(Persona.MEERA) | key,
    )

    assert by_manager.status_code == 403
    assert first.status_code == 201, first.text
    assert (replay.status_code, replay.json()) == (201, first.json())
    assert replay.headers["Idempotent-Replayed"] == "true"
    assert other_body.status_code == 422
    assert fetch_all(
        company.owner_url,
        "SELECT count(*) FROM app.applications WHERE requisition_id = %s",
        (jobs["a"],),
    ) == [(1,)]


async def test_who_reads_an_application(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    company_app: FastAPI,
    jobs: dict[str, uuid.UUID],
    people: dict[Persona, Principal],
    other_manager: Principal,
) -> None:
    added = await add_applicant(api, as_(Persona.MEERA), str(jobs["a"]), ADA)
    application = added.json()["id"]
    with psycopg.connect(libpq_url(company.owner_url)) as conn:
        add_interview(
            conn,
            application_id=uuid.UUID(application),
            panel=[employee(people[Persona.PRIYA])],
            scheduled_by=people[Persona.MEERA].user_id,
        )

    seen = {
        persona: (await api.get(f"{RECRUITING}/applications/{application}", headers=as_(persona)))
        for persona in (Persona.ARJUN, Persona.PRIYA, Persona.MEERA, Persona.KABIR, Persona.ROHAN)
    }
    hidden = await api.get(
        f"{RECRUITING}/applications/{application}", headers=bearer(company_app, other_manager)
    )

    assert {persona: response.status_code for persona, response in seen.items()} == dict.fromkeys(
        seen, 200
    )
    assert seen[Persona.PRIYA].json()["allowed_moves"] == []
    assert seen[Persona.ARJUN].headers["ETag"] == '"1"'
    assert hidden.status_code == 404


async def test_other_applications_show_only_what_the_caller_may_see(
    api: httpx.AsyncClient, as_: SignIn, jobs: dict[str, uuid.UUID]
) -> None:
    for_a = await add_applicant(api, as_(Persona.MEERA), str(jobs["a"]), ADA)
    for_b = await add_applicant(api, as_(Persona.MEERA), str(jobs["b"]), ADA)

    arjun = await api.get(
        f"{RECRUITING}/applications/{for_a.json()['id']}", headers=as_(Persona.ARJUN)
    )
    meera = await api.get(
        f"{RECRUITING}/applications/{for_a.json()['id']}", headers=as_(Persona.MEERA)
    )

    assert arjun.json()["other_applications"] == []
    (other,) = meera.json()["other_applications"]
    assert (other["id"], other["requisition_id"], other["stage"]) == (
        for_b.json()["id"],
        str(jobs["b"]),
        "applied",
    )
    assert other["job_title"] == "Probe engineer"


async def test_the_timeline_tells_what_happened_as_far_as_the_caller_may_see(
    api: httpx.AsyncClient,
    as_: SignIn,
    jobs: dict[str, uuid.UUID],
    people: dict[Persona, Principal],
) -> None:
    added = (await add_applicant(api, as_(Persona.MEERA), str(jobs["a"]), ADA)).json()
    screened = (await move(api, as_(Persona.ARJUN), added, "screening")).json()
    interviewed = (await move(api, as_(Persona.ARJUN), screened, "interview")).json()
    interview = (
        await schedule(api, as_(Persona.ARJUN), added["id"], [employee(people[Persona.PRIYA])])
    ).json()
    scored = await score(api, as_(Persona.PRIYA), interview["id"])
    assert scored.status_code == 201, scored.text
    await move(api, as_(Persona.ARJUN), interviewed, "rejected", reason="skills_mismatch")

    response = await api.get(
        f"{RECRUITING}/applications/{added['id']}/timeline", headers=as_(Persona.ARJUN)
    )

    assert response.status_code == 200, response.text
    entries = response.json()
    assert [entry["kind"] for entry in entries] == [
        "moved",
        "moved",
        "moved",
        "interview_scheduled",
        "scorecard_submitted",
        "moved",
    ]
    assert [
        (entry["from_stage"], entry["to_stage"]) for entry in entries if entry["kind"] == "moved"
    ] == [
        (None, "applied"),
        ("applied", "screening"),
        ("screening", "interview"),
        ("interview", "rejected"),
    ]
    assert entries[-1]["reason"] == "skills_mismatch"
    assert entries[4]["actor"]["name"] == "Priya Nair"
    assert entries[1]["actor"] == {"id": str(people[Persona.ARJUN].user_id), "name": "Arjun Mehta"}


async def test_hr_edits_a_candidate_and_an_email_stays_one_persons(
    api: httpx.AsyncClient, as_: SignIn, jobs: dict[str, uuid.UUID]
) -> None:
    ada = (await add_applicant(api, as_(Persona.MEERA), str(jobs["a"]), ADA)).json()["candidate"]
    bea = (
        await add_applicant(api, as_(Persona.MEERA), str(jobs["b"]), "bea.probe@example.com")
    ).json()["candidate"]
    candidate_path = f"{RECRUITING}/candidates/{ada['id']}"

    moved = await api.patch(
        candidate_path,
        json={"location": "Pune", "last_name": "Lovelace"},
        headers=as_(Persona.MEERA) | if_match(1),
    )
    taken = await api.patch(
        candidate_path, json={"email": bea["email"]}, headers=as_(Persona.MEERA) | if_match(2)
    )
    by_manager = await api.patch(
        candidate_path, json={"location": "Goa"}, headers=as_(Persona.ARJUN) | if_match(2)
    )
    stale = await api.patch(
        candidate_path, json={"location": "Goa"}, headers=as_(Persona.MEERA) | if_match(1)
    )

    assert moved.status_code == 200, moved.text
    assert (moved.json()["location"], moved.json()["last_name"], moved.json()["version"]) == (
        "Pune",
        "Lovelace",
        2,
    )
    assert moved.headers["ETag"] == '"2"'
    assert (taken.status_code, taken.json()["type"]) == (409, f"{PROBLEM}conflict")
    assert by_manager.status_code == 403
    assert stale.status_code == 412


async def test_an_application_from_the_careers_form_tells_hr_and_writes_the_acknowledgement(
    company: Database, jobs: dict[str, uuid.UUID]
) -> None:
    async with sessions_on(company.app_url) as sessions:
        async with transaction(sessions, system_context("careers")) as session:
            application = await add_application(
                session,
                jobs["a"],
                CandidateIn(first_name="Ada", last_name="Probe", email=ADA),
                source=ApplicationSource.CAREERS,
                cover_note=None,
                referred_by=None,
                created_by=None,
                company_name="Azulejo Labs",
            )
        ((event_id,),) = fetch_all(
            company.owner_url,
            "SELECT id FROM app.domain_events WHERE topic = 'application.received' "
            "AND aggregate_id = %s",
            (application.id,),
        )
        async with transaction(sessions, system_context("test")) as session:
            event = await session.get(DomainEvent, event_id)
            assert event is not None
            told = await messages_for(session, event)
            emails = await external_emails_for(session, event)

    hr = fetch_all(
        company.owner_url,
        "SELECT email::text FROM app.users WHERE role = 'hr' AND is_active ORDER BY id",
    )
    assert {message.recipient.email for message in told} == {"arjun.mehta@example.com"} | {
        email for (email,) in hr
    }
    assert {message.title for message in told} == {"Ada Probe applied for Probe engineer"}
    (email,) = emails
    assert (email.to, email.subject) == (ADA, "We received your application for Probe engineer")
    assert email.body.endswith(
        "You receive this email because you applied for a job at Azulejo Labs. "
        "This is a demo: nothing was sent.\n"
    )


async def test_hr_reads_the_offer_steps_and_who_cancelled_in_the_timeline(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    jobs: dict[str, uuid.UUID],
    people: dict[Persona, Principal],
) -> None:
    added = (await add_applicant(api, as_(Persona.MEERA), str(jobs["a"]), ADA)).json()
    screened = (await move(api, as_(Persona.ARJUN), added, "screening")).json()
    interviewing = (await move(api, as_(Persona.ARJUN), screened, "interview")).json()
    interview = (
        await schedule(api, as_(Persona.ARJUN), added["id"], [employee(people[Persona.PRIYA])])
    ).json()
    await api.post(
        f"{RECRUITING}/interviews/{interview['id']}/cancel",
        json={"reason": "The panel is away."},
        headers=as_(Persona.ARJUN) | if_match(1),
    )
    offered = await move(api, as_(Persona.MEERA), interviewing, "offer")
    assert offered.status_code == 200, offered.text
    offer = await api.post(
        f"{RECRUITING}/offers",
        json=offer_body(
            added["id"], template_id(company.owner_url), grade=a_grade(company.owner_url)
        ),
        headers=as_(Persona.MEERA),
    )
    assert offer.status_code == 201, offer.text
    sent = await offer_step(api, as_(Persona.MEERA), offer.json(), "send")
    await offer_step(api, as_(Persona.MEERA), sent.json(), "withdraw", {"reason": "Budget cut."})

    hr = await api.get(
        f"{RECRUITING}/applications/{added['id']}/timeline", headers=as_(Persona.MEERA)
    )
    manager = await api.get(
        f"{RECRUITING}/applications/{added['id']}/timeline", headers=as_(Persona.ARJUN)
    )

    kinds = [entry["kind"] for entry in hr.json() if entry["kind"] != "moved"]
    assert kinds == [
        "interview_scheduled",
        "interview_cancelled",
        "offer_created",
        "offer_sent",
        "offer_withdrawn",
    ]
    by_kind = {entry["kind"]: entry for entry in hr.json()}
    assert by_kind["interview_cancelled"]["actor"]["name"] == "Arjun Mehta"
    assert by_kind["interview_cancelled"]["note"] == "The panel is away."
    assert (by_kind["offer_withdrawn"]["actor"]["name"], by_kind["offer_withdrawn"]["note"]) == (
        "Meera Iyer",
        "Budget cut.",
    )
    assert not [entry for entry in manager.json() if entry["kind"].startswith("offer_")]
