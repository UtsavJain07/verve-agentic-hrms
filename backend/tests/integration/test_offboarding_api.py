"""Exits and their offboarding checklists: started on exit, signed off the night after.

An exit starts the leaver's offboarding checklist, anchored on the last working day, and cancels an
unfinished onboarding. The night after the last working day the exits job turns the sign-in off
and completes the "turn off the sign-in" task in the same transaction; an exit dated before today
does both at once.
"""

from datetime import date, timedelta
from typing import Any, LiteralString

import httpx
import psycopg
import pytest
from fastapi import FastAPI

from testkit import sign_in_as
from testkit.databases import Database, fetch_all
from testkit.rls import persona_principals, sessions_on
from verve.core.context import system_context
from verve.core.db import libpq_url, transaction
from verve.modules.identity.schemas import Persona
from verve.modules.onboarding.checklists import REVOKED_NOTE
from verve.modules.org import service as org_service

V1 = "/api/v1"
PROBLEM = "urn:verve:problem:"
LEAVER_TASKS: LiteralString = (
    "SELECT t.title, t.owner_role, t.due_on, t.action, t.status, t.done_by, t.note "
    "FROM app.checklist_tasks t JOIN app.checklists c ON c.id = t.checklist_id "
    "WHERE c.employee_id = %s AND c.kind = 'offboarding' ORDER BY t.sort_order"
)


def value(company: Database, query: LiteralString, *params: Any) -> Any:
    ((found,),) = fetch_all(company.owner_url, query, params)
    return found


def problem_type(response: httpx.Response) -> str:
    return str(response.json()["type"]).removeprefix(PROBLEM)


async def leave(
    api: httpx.AsyncClient, hr: dict[str, str], employee_id: object, last_day: date
) -> httpx.Response:
    return await api.post(
        f"{V1}/people/{employee_id}/exit",
        headers=hr,
        json={"exit_date": last_day.isoformat(), "reason": "Moving abroad"},
    )


async def test_an_exit_starts_offboarding_from_the_last_working_day(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    hr = await sign_in_as(api, "meera")
    people = persona_principals(company.owner_url)
    priya, arjun = people[Persona.PRIYA].employee_id, people[Persona.ARJUN].employee_id
    last_day = company_app.state.clock.today() + timedelta(days=30)

    response = await leave(api, hr, priya, last_day)

    assert response.status_code == 200, response.text
    tasks = fetch_all(company.owner_url, LEAVER_TASKS, (priya,))
    # The leaver's own tasks fall on or before the last day; IT's comes the day after.
    assert [(title, role, due) for title, role, due, *_ in tasks] == [
        ("Hand over open work", "employee", last_day - timedelta(days=5)),
        ("Plan the handover and tell the team", "manager", last_day - timedelta(days=3)),
        ("Return the laptop and badge", "employee", last_day),
        ("Hold the exit interview", "hr", last_day),
        ("Turn off the sign-in", "it", last_day + timedelta(days=1)),
        ("Pay the final settlement", "hr", last_day + timedelta(days=30)),
    ]
    assert {status for *_, status, _, _ in tasks} == {"open"}
    anchor = value(
        company,
        "SELECT anchor_date FROM app.checklists WHERE employee_id = %s AND kind = 'offboarding'",
        priya,
    )
    assert anchor == last_day
    # The leaver hears of their own tasks too; so do their manager, HR and the admins.
    audiences = fetch_all(
        company.owner_url,
        "SELECT payload ->> 'audience', payload ->> 'assignee_id', (payload ->> 'tasks')::int "
        "FROM app.domain_events WHERE topic = 'checklist.created' "
        "AND payload ->> 'employee_id' = %s",
        (str(priya),),
    )
    assert sorted(audiences, key=str) == sorted(
        [("hr", None, 2), ("it", None, 1), ("person", str(arjun), 1), ("person", str(priya), 2)],
        key=str,
    )


async def test_an_exit_cancels_an_unfinished_onboarding(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    hr = await sign_in_as(api, "meera")
    joiner = value(
        company,
        "SELECT employee_id FROM app.checklists WHERE kind = 'onboarding' AND status = 'active' "
        "ORDER BY anchor_date DESC, id LIMIT 1",
    )
    last_day = company_app.state.clock.today() + timedelta(days=10)

    response = await leave(api, hr, joiner, last_day)

    assert response.status_code == 200, response.text
    statuses = fetch_all(
        company.owner_url,
        "SELECT kind, status FROM app.checklists WHERE employee_id = %s ORDER BY kind",
        (joiner,),
    )
    assert statuses == [("offboarding", "active"), ("onboarding", "cancelled")]
    assert (
        value(
            company,
            "SELECT count(*) FROM audit.audit_log WHERE action = 'checklist.cancelled' "
            "AND entity_id = (SELECT id FROM app.checklists WHERE employee_id = %s "
            "AND kind = 'onboarding')",
            joiner,
        )
        == 1
    )


async def test_an_exit_dated_before_today_turns_the_sign_in_off_at_once(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    hr = await sign_in_as(api, "meera")
    priya = persona_principals(company.owner_url)[Persona.PRIYA].employee_id
    yesterday = company_app.state.clock.today() - timedelta(days=1)

    response = await leave(api, hr, priya, yesterday)

    assert response.status_code == 200, response.text
    revoke = [task for task in fetch_all(company.owner_url, LEAVER_TASKS, (priya,)) if task[3]]
    assert revoke == [
        (
            "Turn off the sign-in",
            "it",
            yesterday + timedelta(days=1),
            "revoke_access",
            "done",
            None,
            REVOKED_NOTE,
        )
    ]
    assert value(company, "SELECT is_active FROM app.users WHERE employee_id = %s", priya) is False
    assert (
        value(
            company,
            "SELECT status FROM app.checklists WHERE employee_id = %s AND kind = 'offboarding'",
            priya,
        )
        == "active"
    )


@pytest.mark.parametrize("close_the_rest", [False, True])
async def test_the_exits_job_completes_the_revoke_task_the_night_after_the_last_day(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI, close_the_rest: bool
) -> None:
    hr = await sign_in_as(api, "meera")
    priya = persona_principals(company.owner_url)[Persona.PRIYA].employee_id
    today = company_app.state.clock.today()
    assert (await leave(api, hr, priya, today)).status_code == 200
    if close_the_rest:
        rows = fetch_all(
            company.owner_url,
            "SELECT t.id, t.version FROM app.checklist_tasks t JOIN app.checklists c "
            "ON c.id = t.checklist_id WHERE c.employee_id = %s AND c.kind = 'offboarding' "
            "AND t.action IS NULL",
            (priya,),
        )
        for task_id, version in rows:
            done = await api.post(
                f"{V1}/onboarding/tasks/{task_id}/complete",
                headers=hr | {"If-Match": f'"{version}"'},
                json={},
            )
            assert done.status_code == 200, done.text

    async with (
        sessions_on(company.app_url) as sessions,
        transaction(sessions, system_context("test")) as session,
    ):
        completed = await org_service.apply_exits(session, today + timedelta(days=1))

    assert completed == 1
    assert value(company, "SELECT is_active FROM app.users WHERE employee_id = %s", priya) is False
    revoke = [task for task in fetch_all(company.owner_url, LEAVER_TASKS, (priya,)) if task[3]]
    assert [task[4:] for task in revoke] == [("done", None, REVOKED_NOTE)]
    status = value(
        company,
        "SELECT status FROM app.checklists WHERE employee_id = %s AND kind = 'offboarding'",
        priya,
    )
    assert status == ("completed" if close_the_rest else "active")


async def test_an_exit_is_refused_while_the_person_hires_for_an_unfinished_job(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    hr = await sign_in_as(api, "meera")
    # Priya has no reports and heads no department, so only the open job stands in the way.
    priya = persona_principals(company.owner_url)[Persona.PRIYA].employee_id
    with psycopg.connect(libpq_url(company.owner_url)) as conn:
        conn.execute(
            "UPDATE app.requisitions SET hiring_manager_id = %s WHERE id = "
            "(SELECT id FROM app.requisitions WHERE status = 'open' ORDER BY id LIMIT 1)",
            (priya,),
        )

    response = await leave(api, hr, priya, company_app.state.clock.today() + timedelta(days=30))

    assert (response.status_code, problem_type(response)) == (409, "has-open-requisitions")
    assert "a job opening" in response.json()["detail"]
    assert (
        value(
            company,
            "SELECT count(*) FROM app.checklists WHERE employee_id = %s AND kind = 'offboarding'",
            priya,
        )
        == 0
    )
