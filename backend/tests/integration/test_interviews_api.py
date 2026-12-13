"""Interviews through the API: scheduling a panel, rescheduling, cancelling, and the invites.

Job A is open and Arjun hires for it; a second manager hires for other jobs. Priya, an employee,
and Meera (HR) sit on panels. The candidate's invite is an email with an iCalendar entry; the
tests read what the email consumer would write, from the recorded events. The frozen clock reads
10:00 in Kolkata on Monday 26 October 2026.
"""

import uuid
from collections.abc import Callable
from datetime import timedelta
from typing import Any, Final

import httpx
import psycopg
import pytest
from fastapi import FastAPI

from testkit import bearer
from testkit.databases import Database, fetch_all
from testkit.people import someone
from testkit.recruiting import (
    RECRUITING,
    TOMORROW_AT_TEN,
    add_application,
    add_candidate,
    add_requisition,
    if_match,
    schedule,
    score,
)
from testkit.rls import sessions_on
from verve.core.context import system_context
from verve.core.db import libpq_url, transaction
from verve.core.security import Principal
from verve.modules.events.models import DomainEvent
from verve.modules.identity.schemas import Persona
from verve.modules.notifications.messages import external_emails_for, messages_for
from verve.modules.notifications.rules import ExternalEmail

type SignIn = Callable[[Persona], dict[str, str]]

PROBLEM: Final = "urn:verve:problem:"


def employee(principal: Principal) -> uuid.UUID:
    assert principal.employee_id is not None
    return principal.employee_id


@pytest.fixture
def job_a(company: Database, people: dict[Persona, Principal]) -> uuid.UUID:
    with psycopg.connect(libpq_url(company.owner_url)) as conn:
        return add_requisition(
            conn,
            hiring_manager_id=employee(people[Persona.ARJUN]),
            created_by=people[Persona.MEERA].user_id,
        )


def applicant(company: Database, job: uuid.UUID, stage: str = "screening") -> str:
    with psycopg.connect(libpq_url(company.owner_url)) as conn:
        candidate = add_candidate(conn, "Ada", f"Probe{uuid.uuid4().hex[:6]}")
        return str(add_application(conn, requisition_id=job, candidate_id=candidate, stage=stage))


async def told(company: Database, topic: str, interview_id: str) -> list[Any]:
    """Return the messages and candidate emails of an interview's events of a topic, in order."""
    found = []
    events = fetch_all(
        company.owner_url,
        "SELECT id FROM app.domain_events WHERE topic = %s AND aggregate_id = %s ORDER BY id",
        (topic, interview_id),
    )
    async with sessions_on(company.app_url) as sessions:
        for (event_id,) in events:
            async with transaction(sessions, system_context("test")) as session:
                event = await session.get(DomainEvent, event_id)
                assert event is not None
                found.append(
                    (await messages_for(session, event), await external_emails_for(session, event))
                )
    return found


def calendar_of(email: ExternalEmail) -> dict[str, str]:
    """Return the content lines of an email's calendar entry, unfolded, by name."""
    block = email.body[email.body.index("BEGIN:VCALENDAR") :]
    assert block.endswith("\r\nEND:VCALENDAR\r\n")
    lines = block.replace("\r\n ", "").split("\r\n")
    return {line.split(":", 1)[0].split(";")[0]: line for line in lines if line}


async def test_scheduling_invites_the_panel_and_writes_the_candidates_invite(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    job_a: uuid.UUID,
    people: dict[Persona, Principal],
) -> None:
    application = applicant(company, job_a)
    panel = [employee(people[Persona.PRIYA]), employee(people[Persona.MEERA])]

    response = await schedule(api, as_(Persona.ARJUN), application, panel)

    assert response.status_code == 201, response.text
    interview = response.json()
    assert response.headers["ETag"] == '"1"'
    assert interview["meeting_link"] == f"https://meet.example.com/{interview['id']}"
    assert (interview["status"], interview["my_seat"], interview["location"]) == (
        "scheduled",
        None,
        None,
    )
    assert [seat["name"] for seat in interview["panel"]] == ["Priya Nair", "Meera Iyer"]
    assert interview["job_title"] == "Probe engineer"
    ((messages, emails),) = await told(company, "interview.scheduled", interview["id"])
    assert {message.recipient.email for message in messages} == {
        "priya.nair@example.com",
        "meera.iyer@example.com",
    }
    assert {message.title for message in messages} == {
        f"Interview with {interview['candidate_name']} on Tue 27 Oct 2026, 10:00 IST"
    }
    (email,) = emails
    assert email.subject == "Your interview for Probe engineer at Azulejo Labs"
    calendar = calendar_of(email)
    assert calendar["METHOD"] == "METHOD:REQUEST"
    assert calendar["SEQUENCE"] == "SEQUENCE:0"
    assert calendar["UID"] == f"UID:{interview['id']}@example.com"
    assert calendar["DTSTART"] == "DTSTART:20261027T043000Z"
    assert calendar["DTEND"] == "DTEND:20261027T053000Z"
    assert calendar["STATUS"] == "STATUS:CONFIRMED"
    assert calendar["ORGANIZER"] == "ORGANIZER;CN=Arjun Mehta:mailto:arjun.mehta@example.com"


async def test_a_reschedule_raises_the_sequence_and_a_cancellation_cancels_the_entry(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    job_a: uuid.UUID,
    people: dict[Persona, Principal],
) -> None:
    application = applicant(company, job_a)
    interview = (
        await schedule(api, as_(Persona.MEERA), application, [employee(people[Persona.PRIYA])])
    ).json()
    later = TOMORROW_AT_TEN + timedelta(days=1)

    moved = await api.patch(
        f"{RECRUITING}/interviews/{interview['id']}",
        json={"starts_at": later.isoformat(), "ends_at": (later + timedelta(hours=1)).isoformat()},
        headers=as_(Persona.MEERA) | if_match(1),
    )
    cancelled = await api.post(
        f"{RECRUITING}/interviews/{interview['id']}/cancel",
        json={"reason": "The panel is away."},
        headers=as_(Persona.MEERA) | if_match(2),
    )
    again = await api.post(
        f"{RECRUITING}/interviews/{interview['id']}/cancel",
        json={"reason": "Twice."},
        headers=as_(Persona.MEERA) | if_match(3),
    )
    moved_again = await api.patch(
        f"{RECRUITING}/interviews/{interview['id']}",
        json={"starts_at": later.isoformat(), "ends_at": (later + timedelta(hours=2)).isoformat()},
        headers=as_(Persona.MEERA) | if_match(3),
    )

    assert moved.status_code == 200, moved.text
    assert (moved.json()["version"], moved.json()["starts_at"]) == (2, "2026-10-28T04:30:00.000Z")
    assert cancelled.status_code == 200, cancelled.text
    assert (cancelled.json()["status"], cancelled.json()["cancel_reason"]) == (
        "cancelled",
        "The panel is away.",
    )
    assert (again.status_code, again.json()["type"]) == (409, f"{PROBLEM}interview-state")
    assert moved_again.status_code == 409
    (_, (rescheduled_messages, (rescheduled,))) = await told(
        company, "interview.scheduled", interview["id"]
    )
    assert calendar_of(rescheduled)["SEQUENCE"] == "SEQUENCE:1"
    assert "This replaces the time we sent before." in rescheduled.body
    assert {message.title for message in rescheduled_messages} == {
        f"New time for the interview with {interview['candidate_name']}"
    }
    ((cancel_messages, (cancellation,)),) = await told(
        company, "interview.cancelled", interview["id"]
    )
    calendar = calendar_of(cancellation)
    assert (calendar["METHOD"], calendar["STATUS"], calendar["SEQUENCE"]) == (
        "METHOD:CANCEL",
        "STATUS:CANCELLED",
        "SEQUENCE:2",
    )
    assert "The panel is away." not in cancellation.body
    assert [message.body for message in cancel_messages] == ["The panel is away."]


@pytest.mark.parametrize(
    ("changes", "status", "problem"),
    [
        ({"starts_at": "2026-10-26T09:00:00+05:30"}, 422, "interview-slot"),
        ({"ends_at": "2026-10-27T15:00:01+05:30"}, 422, "interview-slot"),
        ({"ends_at": "2026-10-27T10:00:00+05:30"}, 422, "interview-slot"),
        ({"panel": []}, 422, "panel-invalid"),
        ({"mode": "onsite"}, 422, "validation-failed"),
    ],
)
async def test_an_interview_has_a_future_slot_and_a_real_panel(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    job_a: uuid.UUID,
    people: dict[Persona, Principal],
    changes: dict[str, Any],
    status: int,
    problem: str,
) -> None:
    application = applicant(company, job_a)
    body = dict(changes)
    panel = body.pop("panel", [employee(people[Persona.PRIYA])])

    response = await schedule(api, as_(Persona.MEERA), application, panel, **body)

    assert (response.status_code, response.json()["type"]) == (status, f"{PROBLEM}{problem}")


async def test_a_panel_has_up_to_five_different_people_who_still_work_here(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    job_a: uuid.UUID,
    people: dict[Persona, Principal],
) -> None:
    application = applicant(company, job_a)
    six = [
        person
        for (person,) in fetch_all(
            company.owner_url, "SELECT id FROM app.employees WHERE status = 'active' LIMIT 6"
        )
    ]
    (gone,) = fetch_all(
        company.owner_url, "SELECT id FROM app.employees WHERE status = 'exited' LIMIT 1"
    )
    priya = employee(people[Persona.PRIYA])

    too_many = await schedule(api, as_(Persona.MEERA), application, six)
    twice = await schedule(api, as_(Persona.MEERA), application, [priya, priya])
    left = await schedule(api, as_(Persona.MEERA), application, [priya, gone[0]])
    onsite = await schedule(
        api,
        as_(Persona.MEERA),
        application,
        [priya],
        mode="onsite",
        location_id=str(fetch_all(company.owner_url, "SELECT id FROM app.locations LIMIT 1")[0][0]),
    )

    for refused in (too_many, twice, left):
        assert (refused.status_code, refused.json()["type"]) == (422, f"{PROBLEM}panel-invalid")
    assert onsite.status_code == 201, onsite.text
    assert (onsite.json()["meeting_link"], onsite.json()["location"] is not None) == (None, True)


async def test_interviews_are_scheduled_only_at_screening_or_interview(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    job_a: uuid.UUID,
    people: dict[Persona, Principal],
) -> None:
    for stage in ("applied", "offer", "rejected"):
        response = await schedule(
            api,
            as_(Persona.MEERA),
            applicant(company, job_a, stage),
            [employee(people[Persona.PRIYA])],
        )
        assert (response.status_code, response.json()["type"]) == (
            409,
            f"{PROBLEM}interview-state",
        ), stage


async def test_who_schedules_and_who_reads(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    company_app: FastAPI,
    job_a: uuid.UUID,
    people: dict[Persona, Principal],
) -> None:
    other = someone(
        company.owner_url, "u.role = 'manager' AND e.id <> %s", (people[Persona.ARJUN].employee_id,)
    )
    application = applicant(company, job_a)
    priya = employee(people[Persona.PRIYA])
    interview = (
        await schedule(api, as_(Persona.ARJUN), application, [priya, employee(other)])
    ).json()

    by_priya = await schedule(api, as_(Persona.PRIYA), application, [priya])
    by_panelist = await schedule(api, bearer(company_app, other), application, [priya])
    priya_reads = await api.get(
        f"{RECRUITING}/interviews/{interview['id']}", headers=as_(Persona.PRIYA)
    )
    # The seeded company has interviews of its own; a page holds them all.
    mine = await api.get(
        f"{RECRUITING}/interviews", params={"limit": "100"}, headers=as_(Persona.PRIYA)
    )
    everything = await api.get(
        f"{RECRUITING}/interviews", params={"scope": "all"}, headers=as_(Persona.PRIYA)
    )
    hr_all = await api.get(
        f"{RECRUITING}/interviews",
        params={"scope": "all", "from": "2026-10-27", "to": "2026-10-27", "limit": "100"},
        headers=as_(Persona.MEERA),
    )
    hr_later = await api.get(
        f"{RECRUITING}/interviews",
        params={"scope": "all", "from": "2026-10-28", "limit": "100"},
        headers=as_(Persona.MEERA),
    )

    assert by_priya.status_code == 403
    assert (by_panelist.status_code, by_panelist.json()["type"]) == (403, f"{PROBLEM}forbidden")
    assert priya_reads.status_code == 200, priya_reads.text
    seats = {seat["name"]: seat["submitted_at"] for seat in priya_reads.json()["panel"]}
    assert seats["Priya Nair"] is None
    assert priya_reads.json()["my_seat"] == "open"
    assert mine.json()["next_cursor"] is None
    assert interview["id"] in [item["id"] for item in mine.json()["items"]]
    assert {item["my_seat"] for item in mine.json()["items"]} <= {"open", "submitted"}
    assert everything.status_code == 403
    assert hr_all.json()["next_cursor"] is None
    assert interview["id"] in [item["id"] for item in hr_all.json()["items"]]
    assert {item["starts_at"][:10] for item in hr_all.json()["items"]} <= {
        "2026-10-26",
        "2026-10-27",
    }
    assert hr_later.json()["next_cursor"] is None
    assert interview["id"] not in [item["id"] for item in hr_later.json()["items"]]


async def test_a_panelist_who_submitted_stays_on_the_panel(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    job_a: uuid.UUID,
    people: dict[Persona, Principal],
) -> None:
    application = applicant(company, job_a)
    priya, meera = employee(people[Persona.PRIYA]), employee(people[Persona.MEERA])
    interview = (await schedule(api, as_(Persona.ARJUN), application, [priya, meera])).json()
    submitted = await score(api, as_(Persona.PRIYA), interview["id"])
    assert submitted.status_code == 201, submitted.text

    dropped = await api.patch(
        f"{RECRUITING}/interviews/{interview['id']}",
        json={"panel": [str(meera)]},
        headers=as_(Persona.ARJUN) | if_match(1),
    )
    swapped = await api.patch(
        f"{RECRUITING}/interviews/{interview['id']}",
        json={"panel": [str(priya), str(employee(people[Persona.ROHAN]))]},
        headers=as_(Persona.ARJUN) | if_match(1),
    )

    assert (dropped.status_code, dropped.json()["type"]) == (422, f"{PROBLEM}panel-invalid")
    assert dropped.json()["detail"] == "Priya Nair submitted a scorecard and stays on the panel."
    assert swapped.status_code == 200, swapped.text
    # One change, one version, so the candidate's calendar entry moves on by one.
    assert swapped.json()["version"] == 2
    assert [seat["name"] for seat in swapped.json()["panel"]] == ["Priya Nair", "Rohan Kulkarni"]
    assert fetch_all(
        company.owner_url,
        "SELECT count(*) FROM app.interview_panelists WHERE interview_id = %s",
        (interview["id"],),
    ) == [(2,)]
