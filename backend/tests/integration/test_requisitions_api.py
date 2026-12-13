"""Requisitions through the API: drafting, listing, editing and every step to closed.

Arjun is a manager and hires for their own jobs; a second manager hires for others. Meera is
HR, Kabir the admin and Priya an employee, who has no recruiting permissions. The frozen clock
reads 10:00 in Kolkata on Monday 26 October 2026.
"""

import uuid
from collections.abc import Callable
from typing import Any, Final

import httpx
import psycopg
import pytest

from testkit.databases import Database, fetch_all
from testkit.people import someone
from testkit.recruiting import (
    RECRUITING,
    add_application,
    add_candidate,
    add_interview,
    create_requisition,
    if_match,
    open_requisition,
    requisition_body,
    requisition_step,
)
from testkit.rls import sessions_on, user_context
from verve.core.db import libpq_url, transaction
from verve.core.security import Principal
from verve.modules.identity.schemas import Persona
from verve.modules.recruiting.requisitions import unfinished_requisitions

type SignIn = Callable[[Persona], dict[str, str]]

PROBLEM: Final = "urn:verve:problem:"


def employee(principal: Principal) -> uuid.UUID:
    assert principal.employee_id is not None
    return principal.employee_id


def path(requisition: dict[str, Any]) -> str:
    return f"{RECRUITING}/requisitions/{requisition['id']}"


async def test_a_manager_drafts_a_requisition_only_for_themselves(
    api: httpx.AsyncClient, as_: SignIn, company: Database, people: dict[Persona, Principal]
) -> None:
    arjun, meera = people[Persona.ARJUN], people[Persona.MEERA]

    own = await api.post(
        f"{RECRUITING}/requisitions",
        json=requisition_body(company.owner_url, employee(arjun)),
        headers=as_(Persona.ARJUN),
    )
    for_meera = await api.post(
        f"{RECRUITING}/requisitions",
        json=requisition_body(company.owner_url, employee(meera)),
        headers=as_(Persona.ARJUN),
    )
    by_priya = await api.post(
        f"{RECRUITING}/requisitions",
        json=requisition_body(company.owner_url, employee(arjun)),
        headers=as_(Persona.PRIYA),
    )

    assert own.status_code == 201, own.text
    created = own.json()
    assert (created["status"], created["version"], own.headers["ETag"]) == ("draft", 1, '"1"')
    assert created["hiring_manager"]["name"] == "Arjun Mehta"
    assert created["created_by"] == {"id": str(arjun.user_id), "name": "Arjun Mehta"}
    assert created["allowed_actions"] == ["update", "submit", "delete"]
    assert created["stage_counts"] == dict.fromkeys(created["stage_counts"], 0)
    assert (for_meera.status_code, for_meera.json()["type"]) == (
        422,
        f"{PROBLEM}hiring-manager-invalid",
    )
    assert by_priya.status_code == 403


@pytest.mark.parametrize(
    ("condition", "detail"),
    [
        ("u.role = 'employee'", "The hiring manager must sign in as a manager, HR or an admin."),
        (
            "e.status = 'notice'",
            "The hiring manager must be an employee who is active, not leaving.",
        ),
    ],
)
async def test_the_hiring_manager_must_be_someone_who_may_hire(
    api: httpx.AsyncClient, as_: SignIn, company: Database, condition: Any, detail: str
) -> None:
    person = someone(company.owner_url, condition)

    response = await api.post(
        f"{RECRUITING}/requisitions",
        json=requisition_body(company.owner_url, employee(person)),
        headers=as_(Persona.MEERA),
    )

    assert response.status_code == 422, response.text
    assert (response.json()["type"], response.json()["detail"]) == (
        f"{PROBLEM}hiring-manager-invalid",
        detail,
    )


@pytest.mark.parametrize(
    ("band", "problem"),
    [
        ({"grade_from": "Z9", "grade_to": "L5"}, "unknown-grade"),
        ({"grade_from": "L5", "grade_to": "L3"}, "grade-band-invalid"),
        ({"grade_from": "L3"}, "validation-failed"),
    ],
)
async def test_the_grade_band_comes_from_the_ladder_the_right_way_up(
    api: httpx.AsyncClient,
    as_: SignIn,
    company: Database,
    people: dict[Persona, Principal],
    band: dict[str, str],
    problem: str,
) -> None:
    response = await api.post(
        f"{RECRUITING}/requisitions",
        json=requisition_body(company.owner_url, employee(people[Persona.ARJUN]), **band),
        headers=as_(Persona.MEERA),
    )

    assert (response.status_code, response.json()["type"]) == (422, f"{PROBLEM}{problem}")


async def test_hr_and_admins_list_every_requisition_and_managers_their_own(
    api: httpx.AsyncClient, as_: SignIn, company: Database, people: dict[Persona, Principal]
) -> None:
    other = someone(
        company.owner_url, "u.role = 'manager' AND e.id <> %s", (people[Persona.ARJUN].employee_id,)
    )
    arjuns = [
        await create_requisition(
            api,
            as_(Persona.ARJUN),
            requisition_body(company.owner_url, employee(people[Persona.ARJUN]), title=title),
        )
        for title in ("First probe job", "Second probe job", "Third probe job")
    ]
    theirs = await create_requisition(
        api, as_(Persona.MEERA), requisition_body(company.owner_url, employee(other))
    )
    # The seeded company has jobs of its own; this test looks at the ones it made.
    made = {requisition["id"] for requisition in [*arjuns, theirs]}

    async def listed(persona: Persona, **params: str) -> list[dict[str, Any]]:
        cards: list[dict[str, Any]] = []
        cursor = None
        while True:
            query = params | {"limit": "2"} | ({"cursor": cursor} if cursor else {})
            page = await api.get(f"{RECRUITING}/requisitions", params=query, headers=as_(persona))
            assert page.status_code == 200, page.text
            cards += page.json()["items"]
            cursor = page.json()["next_cursor"]
            if cursor is None:
                return cards

    def ours(cards: list[dict[str, Any]]) -> list[str]:
        return [card["id"] for card in cards if card["id"] in made]

    arjun = await listed(Persona.ARJUN)
    drafts = await listed(Persona.KABIR, status="draft")
    opened = await listed(Persona.MEERA, status="open")

    assert ours(arjun) == [requisition["id"] for requisition in reversed(arjuns)]
    assert {card["hiring_manager"]["id"] for card in arjun} == {
        str(people[Persona.ARJUN].employee_id)
    }
    assert len({card["id"] for card in arjun}) == len(arjun)
    assert set(ours(await listed(Persona.MEERA))) == made
    assert set(ours(await listed(Persona.KABIR))) == made
    assert set(ours(drafts)) == made
    assert {card["status"] for card in drafts} == {"draft"}
    assert ours(opened) == []
    assert {card["status"] for card in opened} == {"open"}


async def test_a_manager_never_sees_another_managers_requisition(
    api: httpx.AsyncClient, as_: SignIn, company: Database, people: dict[Persona, Principal]
) -> None:
    other = someone(
        company.owner_url, "u.role = 'manager' AND e.id <> %s", (people[Persona.ARJUN].employee_id,)
    )
    theirs = await open_requisition(
        api,
        as_(Persona.MEERA),
        as_(Persona.ROHAN),
        requisition_body(company.owner_url, employee(other)),
    )

    read = await api.get(path(theirs), headers=as_(Persona.ARJUN))
    board = await api.get(f"{path(theirs)}/pipeline", headers=as_(Persona.ARJUN))
    held = await requisition_step(api, as_(Persona.ARJUN), theirs, "hold")

    assert (read.status_code, board.status_code, held.status_code) == (404, 404, 404)


async def test_who_edits_what_and_when(
    api: httpx.AsyncClient, as_: SignIn, company: Database, people: dict[Persona, Principal]
) -> None:
    draft = await create_requisition(
        api,
        as_(Persona.ARJUN),
        requisition_body(company.owner_url, employee(people[Persona.ARJUN])),
    )

    renamed = await api.patch(
        path(draft),
        json={"title": "Staff probe engineer", "grade_from": None, "grade_to": None},
        headers=as_(Persona.ARJUN) | if_match(1),
    )
    handed = await api.patch(
        path(draft),
        json={"hiring_manager_id": str(people[Persona.MEERA].employee_id)},
        headers=as_(Persona.ARJUN) | if_match(2),
    )
    stale = await api.patch(
        path(draft), json={"openings": 3}, headers=as_(Persona.ARJUN) | if_match(1)
    )
    missing = await api.patch(path(draft), json={"openings": 3}, headers=as_(Persona.ARJUN))
    submitted = await requisition_step(api, as_(Persona.ARJUN), renamed.json(), "submit")
    late = await api.patch(
        path(draft), json={"openings": 3}, headers=as_(Persona.ARJUN) | if_match(3)
    )
    by_hr = await api.patch(
        path(draft), json={"openings": 3}, headers=as_(Persona.MEERA) | if_match(3)
    )
    nulled = await api.patch(
        path(draft), json={"title": None}, headers=as_(Persona.MEERA) | if_match(4)
    )

    assert renamed.status_code == 200, renamed.text
    assert (renamed.json()["title"], renamed.json()["version"]) == ("Staff probe engineer", 2)
    assert (handed.status_code, handed.json()["type"]) == (403, f"{PROBLEM}forbidden")
    assert stale.status_code == 412
    assert missing.status_code == 428
    assert submitted.status_code == 200, submitted.text
    assert (late.status_code, late.json()["type"]) == (409, f"{PROBLEM}requisition-state")
    assert by_hr.status_code == 200, by_hr.text
    assert by_hr.json()["openings"] == 3
    assert nulled.status_code == 422
    assert fetch_all(
        company.owner_url,
        "SELECT before, after FROM audit.audit_log WHERE entity_id = %s "
        "AND action = 'requisition.updated' ORDER BY at",
        (draft["id"],),
    ) == [
        ({"title": "Probe engineer"}, {"title": "Staff probe engineer"}),
        ({"openings": 2}, {"openings": 3}),
    ]


async def test_openings_never_fall_below_the_people_hired(
    api: httpx.AsyncClient, as_: SignIn, company: Database, people: dict[Persona, Principal]
) -> None:
    job = await open_requisition(
        api,
        as_(Persona.ARJUN),
        as_(Persona.MEERA),
        requisition_body(company.owner_url, employee(people[Persona.ARJUN]), openings=3),
    )
    with psycopg.connect(libpq_url(company.owner_url)) as conn:
        conn.execute("UPDATE app.requisitions SET hired_count = 2 WHERE id = %s", (job["id"],))
    fresh = await api.get(path(job), headers=as_(Persona.MEERA))

    fewer = await api.patch(
        path(job),
        json={"openings": 1},
        headers=as_(Persona.MEERA) | if_match(fresh.json()["version"]),
    )

    assert (fewer.status_code, fewer.json()["errors"][0]["pointer"]) == (422, "/body/openings")


async def test_a_requisition_goes_on_hold_reopens_and_closes(
    api: httpx.AsyncClient, as_: SignIn, company: Database, people: dict[Persona, Principal]
) -> None:
    job = await open_requisition(
        api,
        as_(Persona.ARJUN),
        as_(Persona.MEERA),
        requisition_body(company.owner_url, employee(people[Persona.ARJUN])),
    )
    with psycopg.connect(libpq_url(company.owner_url)) as conn:
        open_one = add_application(
            conn,
            requisition_id=uuid.UUID(job["id"]),
            candidate_id=add_candidate(conn, "Open", "Applicant"),
            stage="interview",
        )
        interview = add_interview(
            conn,
            application_id=open_one,
            panel=[employee(people[Persona.PRIYA])],
            scheduled_by=people[Persona.MEERA].user_id,
        )
        add_application(
            conn,
            requisition_id=uuid.UUID(job["id"]),
            candidate_id=add_candidate(conn, "Closed", "Applicant"),
            stage="rejected",
        )

    held = await requisition_step(api, as_(Persona.ARJUN), job, "hold")
    held_again = await requisition_step(api, as_(Persona.ARJUN), held.json(), "hold")
    reopened = await requisition_step(api, as_(Persona.ARJUN), held.json(), "reopen")
    refused = await requisition_step(
        api, as_(Persona.ARJUN), reopened.json(), "close", {"reason": "cancelled"}
    )
    closed = await requisition_step(
        api,
        as_(Persona.ARJUN),
        reopened.json(),
        "close",
        {"reason": "cancelled", "reject_remaining": True},
    )
    deleted = await api.delete(
        path(job), headers=as_(Persona.ARJUN) | if_match(closed.json()["version"])
    )

    assert (held.status_code, held.json()["status"]) == (200, "on_hold"), held.text
    assert (held_again.status_code, held_again.json()["type"]) == (
        409,
        f"{PROBLEM}requisition-state",
    )
    assert (reopened.status_code, reopened.json()["status"]) == (200, "open")
    assert (refused.status_code, refused.json()["type"]) == (409, f"{PROBLEM}open-applications")
    assert closed.status_code == 200, closed.text
    found = closed.json()
    assert (found["status"], found["closed_reason"], found["allowed_actions"]) == (
        "closed",
        "cancelled",
        [],
    )
    assert found["stage_counts"]["rejected"] == 2
    assert fetch_all(
        company.owner_url,
        "SELECT stage, rejection_reason, closed_from_stage FROM app.applications WHERE id = %s",
        (open_one,),
    ) == [("rejected", "position_filled", "interview")]
    assert fetch_all(
        company.owner_url, "SELECT status FROM app.interviews WHERE id = %s", (interview,)
    ) == [("cancelled",)]
    assert (deleted.status_code, deleted.json()["type"]) == (409, f"{PROBLEM}requisition-state")


async def test_only_a_draft_is_deleted(
    api: httpx.AsyncClient, as_: SignIn, company: Database, people: dict[Persona, Principal]
) -> None:
    draft = await create_requisition(
        api,
        as_(Persona.ARJUN),
        requisition_body(company.owner_url, employee(people[Persona.ARJUN])),
    )

    deleted = await api.delete(path(draft), headers=as_(Persona.ARJUN) | if_match(1))
    gone = await api.get(path(draft), headers=as_(Persona.ARJUN))

    assert deleted.status_code == 204, deleted.text
    assert gone.status_code == 404
    assert fetch_all(
        company.owner_url,
        "SELECT action FROM audit.audit_log WHERE entity_id = %s ORDER BY at",
        (draft["id"],),
    ) == [("requisition.created",), ("requisition.deleted",)]


async def test_unfinished_requisitions_count_every_status_but_closed(
    api: httpx.AsyncClient, as_: SignIn, company: Database, people: dict[Persona, Principal]
) -> None:
    arjun = people[Persona.ARJUN]
    before = fetch_all(
        company.owner_url,
        "SELECT count(*) FROM app.requisitions WHERE hiring_manager_id = %s AND status <> 'closed'",
        (arjun.employee_id,),
    )[0][0]
    await create_requisition(
        api, as_(Persona.ARJUN), requisition_body(company.owner_url, employee(arjun))
    )

    async with (
        sessions_on(company.app_url) as sessions,
        transaction(sessions, user_context(people[Persona.MEERA])) as session,
    ):
        counted = await unfinished_requisitions(session, employee(arjun))
        nobody = await unfinished_requisitions(session, employee(people[Persona.PRIYA]))

    assert (counted, nobody) == (before + 1, 0)
