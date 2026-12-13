"""Scorecards through the API: one per seat, final, and hidden until you submit your own.

Job A is open and Arjun hires for it. Priya, an employee, and Meera (HR) sit on one interview of
an application; a second manager sits on nothing of job A. The frozen clock reads 10:00 in
Kolkata on Monday 26 October 2026.
"""

import uuid
from collections.abc import Callable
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
from verve.modules.notifications.messages import messages_for

type SignIn = Callable[[Persona], dict[str, str]]

PROBLEM: Final = "urn:verve:problem:"


def employee(principal: Principal) -> uuid.UUID:
    assert principal.employee_id is not None
    return principal.employee_id


@pytest.fixture
async def interview(
    api: httpx.AsyncClient, as_: SignIn, company: Database, people: dict[Persona, Principal]
) -> dict[str, Any]:
    """An interview of an application to job A, with Priya and Meera on the panel."""
    with psycopg.connect(libpq_url(company.owner_url)) as conn:
        job = add_requisition(
            conn,
            hiring_manager_id=employee(people[Persona.ARJUN]),
            created_by=people[Persona.MEERA].user_id,
        )
        application = add_application(
            conn,
            requisition_id=job,
            candidate_id=add_candidate(conn, "Ada", "Scored"),
            stage="interview",
        )
    response = await schedule(
        api,
        as_(Persona.ARJUN),
        str(application),
        [employee(people[Persona.PRIYA]), employee(people[Persona.MEERA])],
    )
    assert response.status_code == 201, response.text
    created: dict[str, Any] = response.json()
    return created


async def summary(
    api: httpx.AsyncClient, headers: dict[str, str], interview: dict[str, Any]
) -> dict[str, Any]:
    response = await api.get(
        f"{RECRUITING}/applications/{interview['application_id']}/scorecards", headers=headers
    )
    assert response.status_code == 200, response.text
    found: dict[str, Any] = response.json()
    return found


async def test_a_panelist_submits_one_final_scorecard(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    company_app: FastAPI,
    interview: dict[str, Any],
    people: dict[Persona, Principal],
) -> None:
    other = someone(
        company.owner_url, "u.role = 'manager' AND e.id <> %s", (people[Persona.ARJUN].employee_id,)
    )

    first = await score(
        api, as_(Persona.PRIYA), interview["id"], rating=4, recommendation="strong_yes"
    )
    second = await score(api, as_(Persona.PRIYA), interview["id"])
    by_manager = await score(api, as_(Persona.ARJUN), interview["id"])
    by_stranger = await score(api, bearer(company_app, other), interview["id"])
    incomplete = await api.post(
        f"{RECRUITING}/interviews/{interview['id']}/scorecards",
        json={"ratings": {"role_skills": 3}, "recommendation": "yes", "notes": "Short."},
        headers=as_(Persona.MEERA),
    )

    assert first.status_code == 201, first.text
    card = first.json()
    assert (card["interviewer_name"], card["recommendation"], card["interview_kind"]) == (
        "Priya Nair",
        "strong_yes",
        "technical",
    )
    assert card["ratings"] == dict.fromkeys(card["ratings"], 4)
    assert (second.status_code, second.json()["type"]) == (409, f"{PROBLEM}scorecard-exists")
    assert (by_manager.status_code, by_manager.json()["type"]) == (403, f"{PROBLEM}not-on-panel")
    assert by_stranger.status_code == 404
    assert incomplete.status_code == 422
    assert fetch_all(
        company.owner_url,
        "SELECT submitted_at IS NOT NULL FROM app.interview_panelists "
        "WHERE interview_id = %s ORDER BY employee_id = %s DESC",
        (interview["id"], people[Persona.PRIYA].employee_id),
    ) == [(True,), (False,)]


async def test_others_scorecards_and_the_aggregate_wait_until_you_submit(
    api: httpx.AsyncClient, as_: SignIn, interview: dict[str, Any]
) -> None:
    submitted = await score(api, as_(Persona.PRIYA), interview["id"], rating=4)
    assert submitted.status_code == 201, submitted.text

    meera_before = await summary(api, as_(Persona.MEERA), interview)
    arjun = await summary(api, as_(Persona.ARJUN), interview)
    priya = await summary(api, as_(Persona.PRIYA), interview)
    meera_scored = await score(
        api, as_(Persona.MEERA), interview["id"], rating=2, recommendation="no"
    )
    meera_after = await summary(api, as_(Persona.MEERA), interview)
    done = await api.get(f"{RECRUITING}/interviews/{interview['id']}", headers=as_(Persona.ARJUN))

    assert (meera_before["scorecards"], meera_before["aggregate"]) == ([], None)
    assert meera_before["hidden_until_submitted"] is True
    assert meera_before["awaiting"] == ["Meera Iyer"]
    assert [card["interviewer_name"] for card in arjun["scorecards"]] == ["Priya Nair"]
    assert arjun["hidden_until_submitted"] is False
    assert arjun["aggregate"]["count"] == 1
    assert arjun["aggregate"]["means"] == dict.fromkeys(arjun["aggregate"]["means"], "4.0")
    assert priya["aggregate"]["count"] == 1
    assert meera_scored.status_code == 201, meera_scored.text
    assert meera_after["hidden_until_submitted"] is False
    assert meera_after["awaiting"] == []
    assert meera_after["aggregate"] == {
        "count": 2,
        "means": {
            "role_skills": "3.0",
            "problem_solving": "3.0",
            "communication": "3.0",
            "collaboration": "3.0",
            "ownership": "3.0",
        },
        "recommendations": {"strong_no": 0, "no": 1, "yes": 1, "strong_yes": 0},
    }
    assert done.json()["status"] == "completed"
    assert [seat["submitted_at"] is not None for seat in done.json()["panel"]] == [True, True]


async def test_a_cancelled_interview_takes_no_scorecard(
    api: httpx.AsyncClient, as_: SignIn, interview: dict[str, Any]
) -> None:
    cancelled = await api.post(
        f"{RECRUITING}/interviews/{interview['id']}/cancel",
        json={"reason": "The candidate asked to move it."},
        headers=as_(Persona.ARJUN) | if_match(1),
    )

    refused = await score(api, as_(Persona.PRIYA), interview["id"])
    after = await summary(api, as_(Persona.PRIYA), interview)

    assert cancelled.status_code == 200, cancelled.text
    assert (refused.status_code, refused.json()["type"]) == (409, f"{PROBLEM}interview-state")
    # A seat of a cancelled interview is not open: nothing stays hidden for it.
    assert (after["hidden_until_submitted"], after["awaiting"]) == (False, [])


async def test_a_scorecard_tells_the_hiring_manager(
    api: httpx.AsyncClient, as_: SignIn, company: Database, interview: dict[str, Any]
) -> None:
    submitted = await score(api, as_(Persona.PRIYA), interview["id"])
    ((event_id,),) = fetch_all(
        company.owner_url,
        "SELECT id FROM app.domain_events WHERE topic = 'scorecard.submitted' "
        "AND aggregate_id = %s",
        (submitted.json()["id"],),
    )

    async with (
        sessions_on(company.app_url) as sessions,
        transaction(sessions, system_context("test")) as session,
    ):
        event = await session.get(DomainEvent, event_id)
        assert event is not None
        messages = await messages_for(session, event)

    assert [(message.recipient.email, message.title) for message in messages] == [
        ("arjun.mehta@example.com", "Priya Nair submitted a scorecard for Ada Scored")
    ]
