"""The grade ladder: who reads it, and how it decides grades and the reasons for job changes."""

from typing import Any, Final

import httpx
from fastapi import FastAPI

from testkit import sign_in_as
from testkit.databases import Database, execute, fetch_all
from testkit.talent import one
from verve.modules.identity.personas import PERSONA_EMAILS
from verve.modules.identity.schemas import Persona

V1: Final = "/api/v1"
PROBLEM: Final = "urn:verve:problem:"


def employee_of(company: Database, persona: Persona) -> str:
    return str(
        one(
            company.owner_url,
            "SELECT id FROM app.employees WHERE work_email = %s",
            (PERSONA_EMAILS[persona],),
        )
    )


def new_hire(company: Database, grade: str) -> dict[str, Any]:
    return {
        "first_name": "Ishaan",
        "last_name": "Verma",
        "work_email": "ishaan.verma@example.com",
        "title": "Software Engineer",
        "grade": grade,
        "department_id": str(
            one(company.owner_url, "SELECT id FROM app.departments WHERE code = 'ENG'")
        ),
        "location_id": str(
            one(company.owner_url, "SELECT id FROM app.locations WHERE city = 'Pune'")
        ),
        "manager_id": employee_of(company, Persona.ARJUN),
        "employment_type": "full_time",
        "join_date": "2026-11-02",
    }


def last_action(company: Database, employee_id: str) -> tuple[Any, ...]:
    """The newest audit entry about someone: its action, and the grade before and after."""
    ((action, before, after),) = fetch_all(
        company.owner_url,
        "SELECT action, before -> 'grade', after -> 'grade' FROM audit.audit_log "
        "WHERE entity_id = %s ORDER BY seq DESC LIMIT 1",
        (employee_id,),
    )
    return action, before, after


async def test_everyone_reads_the_ladder_lowest_grade_first(api: httpx.AsyncClient) -> None:
    priya = await sign_in_as(api, "priya")

    response = await api.get(f"{V1}/grades", headers=priya)

    assert response.status_code == 200
    assert [(grade["code"], grade["rank"]) for grade in response.json()] == [
        (f"L{rank}", rank) for rank in range(1, 10)
    ]
    assert response.json()[0]["name"] == "Trainee"


async def test_a_hire_with_a_grade_off_the_ladder_is_refused(
    api: httpx.AsyncClient, company: Database
) -> None:
    hr = await sign_in_as(api, "meera")

    response = await api.post(f"{V1}/people", headers=hr, json=new_hire(company, "L10"))

    assert response.status_code == 422
    problem = response.json()
    assert problem["type"] == f"{PROBLEM}unknown-grade"
    assert problem["errors"][0]["pointer"] == "/body/grade"
    assert "L1, L2" in problem["errors"][0]["detail"]


async def test_an_edit_to_a_grade_off_the_ladder_is_refused(
    api: httpx.AsyncClient, company: Database
) -> None:
    hr = await sign_in_as(api, "meera")
    priya = employee_of(company, Persona.PRIYA)
    profile = await api.get(f"{V1}/people/{priya}", headers=hr)

    response = await api.patch(
        f"{V1}/people/{priya}",
        headers=hr | {"If-Match": profile.headers["etag"]},
        json={"grade": "Senior"},
    )

    assert (response.status_code, response.json()["type"]) == (422, f"{PROBLEM}unknown-grade")


async def test_a_move_down_the_ladder_is_a_demotion_and_sideways_a_transfer(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    hr = await sign_in_as(api, "meera")
    priya = employee_of(company, Persona.PRIYA)
    today = company_app.state.clock.today().isoformat()
    grade = one(company.owner_url, "SELECT grade FROM app.employees WHERE id = %s", (priya,))
    lower = f"L{int(grade[1:]) - 1}"

    demoted = await api.post(
        f"{V1}/people/{priya}/transfer",
        headers=hr,
        json={"effective_from": today, "grade": lower, "reason": "Agreed change of role"},
    )
    demotion = last_action(company, priya)
    renamed = await api.post(
        f"{V1}/people/{priya}/transfer",
        headers=hr,
        json={"effective_from": today, "title": "Platform Engineer", "reason": "New team name"},
    )
    refused = await api.post(
        f"{V1}/people/{priya}/transfer",
        headers=hr,
        json={"effective_from": today, "grade": "Principal", "reason": "Off the ladder"},
    )

    assert (demoted.status_code, demoted.json()["grade"]) == (200, lower)
    assert demotion == ("employee.demoted", grade, lower)
    assert renamed.status_code == 200
    assert last_action(company, priya)[0] == "employee.transferred"
    assert (refused.status_code, refused.json()["type"]) == (422, f"{PROBLEM}unknown-grade")
    reasons = one(
        company.owner_url,
        "SELECT array_agg(reason::text ORDER BY created_at) FROM app.job_history "
        "WHERE employee_id = %s AND effective_from = %s",
        (priya, today),
    )
    assert reasons == ["demotion", "transfer"]


async def test_without_a_ladder_grades_are_free_text_as_before(
    api: httpx.AsyncClient, company: Database
) -> None:
    execute(company.owner_url, "TRUNCATE app.grades")
    hr = await sign_in_as(api, "meera")

    listed = await api.get(f"{V1}/grades", headers=hr)
    hired = await api.post(f"{V1}/people", headers=hr, json=new_hire(company, "Senior"))

    assert (listed.status_code, listed.json()) == (200, [])
    assert (hired.status_code, hired.json()["grade"]) == (201, "Senior")
