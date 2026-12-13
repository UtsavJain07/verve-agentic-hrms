"""The onboarding board, checklists and their tasks, through the API.

People → Add employee starts an onboarding checklist from the seeded templates (everyone joining,
plus Engineering's for an engineer); its owners and HR act on its tasks, anyone else gets 403.
"""

from datetime import date, timedelta
from typing import Any, LiteralString

import httpx
import pytest
from fastapi import FastAPI

from testkit import sign_in_as
from testkit.databases import Database, fetch_all
from testkit.rls import persona_principals
from verve.modules.identity.schemas import Persona

V1 = "/api/v1"
PROBLEM = "urn:verve:problem:"
# The seeded templates: everyone joining has 9 tasks, Engineering joiners 3 more.
EVERYONE_JOINING = 9
ENGINEERING = 3


def value(company: Database, query: LiteralString, *params: Any) -> Any:
    ((found,),) = fetch_all(company.owner_url, query, params)
    return found


def problem_type(response: httpx.Response) -> str:
    return str(response.json()["type"]).removeprefix(PROBLEM)


async def add_engineer(
    api: httpx.AsyncClient, company: Database, hr: dict[str, str], join_date: date
) -> dict[str, Any]:
    """Add an engineer reporting to Arjun, as HR; return the new person."""
    arjun = persona_principals(company.owner_url)[Persona.ARJUN].employee_id
    response = await api.post(
        f"{V1}/people",
        headers=hr,
        json={
            "first_name": "Asha",
            "last_name": "Rao",
            "work_email": "asha.rao@example.com",
            "title": "Software Engineer",
            "grade": "L3",
            "department_id": str(
                value(company, "SELECT id FROM app.departments WHERE code = 'ENG'")
            ),
            "location_id": str(
                value(company, "SELECT id FROM app.locations WHERE city = 'Bengaluru' LIMIT 1")
            ),
            "manager_id": str(arjun),
            "employment_type": "full_time",
            "join_date": join_date.isoformat(),
        },
    )
    assert response.status_code == 201, response.text
    person: dict[str, Any] = response.json()
    return person


async def onboarding_of(
    api: httpx.AsyncClient, hr: dict[str, str], employee_id: str
) -> dict[str, Any]:
    """Return the new person's onboarding checklist, as HR reads it."""
    board = await api.get(f"{V1}/onboarding/checklists", headers=hr, params={"limit": 100})
    assert board.status_code == 200
    (card,) = [card for card in board.json()["items"] if card["employee"]["id"] == employee_id]
    response = await api.get(f"{V1}/onboarding/checklists/{card['id']}", headers=hr)
    assert response.status_code == 200
    assert response.headers["etag"] == f'"{response.json()["version"]}"'
    checklist: dict[str, Any] = response.json()
    return checklist


async def act(
    api: httpx.AsyncClient,
    headers: dict[str, str],
    task: dict[str, Any],
    verb: str,
    body: dict[str, Any] | None = None,
) -> httpx.Response:
    """Complete, reopen or skip a task, with its version in `If-Match`."""
    return await api.post(
        f"{V1}/onboarding/tasks/{task['id']}/{verb}",
        headers=headers | {"If-Match": f'"{task["version"]}"'},
        json=body if body is not None else ({} if verb != "reopen" else None),
    )


async def test_adding_an_employee_starts_their_onboarding_from_the_matching_templates(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    hr = await sign_in_as(api, "meera")
    join_date = company_app.state.clock.today() + timedelta(days=14)
    person = await add_engineer(api, company, hr, join_date)

    checklist = await onboarding_of(api, hr, person["id"])

    arjun = persona_principals(company.owner_url)[Persona.ARJUN].employee_id
    tasks = checklist["tasks"]
    assert (checklist["kind"], checklist["status"]) == ("onboarding", "active")
    assert checklist["anchor_date"] == join_date.isoformat()
    assert (checklist["total"], checklist["done"]) == (EVERYONE_JOINING + ENGINEERING, 0)
    assert [task["sort_order"] for task in tasks] == list(range(len(tasks)))
    # Everyone's tasks come first, then Engineering's; due dates count from the join date.
    assert tasks[0]["title"] == "Send the welcome email and the first-day plan"
    assert tasks[0]["due_on"] == (join_date - timedelta(days=3)).isoformat()
    assert tasks[EVERYONE_JOINING]["title"] == "Grant repository and cloud access"
    owners = {task["owner_role"]: task["assignee"] for task in tasks}
    assert owners["employee"]["id"] == person["id"]
    assert owners["manager"]["id"] == str(arjun)
    assert (owners["hr"], owners["it"]) == (None, None)
    assert all(task["status"] == "open" and not task["overdue"] for task in tasks)
    assert (
        value(
            company,
            "SELECT count(*) FROM audit.audit_log WHERE action = 'checklist.created' "
            "AND entity_id = %s",
            checklist["id"],
        )
        == 1
    )
    # One event for each owner, but not for the joiner, whose sign-in has no password yet.
    audiences = fetch_all(
        company.owner_url,
        "SELECT payload ->> 'audience', (payload ->> 'tasks')::int FROM app.domain_events "
        "WHERE topic = 'checklist.created' AND aggregate_id = %s ORDER BY 1",
        (checklist["id"],),
    )
    # HR: 3 tasks; IT: 2; Arjun, the manager: 4 (the joiner's own 3 are not announced).
    assert audiences == [("hr", 3), ("it", 2), ("person", 4)]


async def test_owners_and_hr_complete_tasks_and_anyone_else_is_refused(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    hr = await sign_in_as(api, "meera")
    person = await add_engineer(api, company, hr, company_app.state.clock.today())
    checklist = await onboarding_of(api, hr, person["id"])
    by_owner = {task["owner_role"]: task for task in checklist["tasks"]}
    arjun, priya = await sign_in_as(api, "arjun"), await sign_in_as(api, "priya")

    refused = await act(api, priya, by_owner["manager"], "complete")
    unseen = await act(api, priya, by_owner["hr"], "complete")
    done = await act(api, arjun, by_owner["manager"], "complete", {"note": "Lunch with the team."})
    hr_done = await act(api, hr, by_owner["hr"], "complete")

    # Priya sees nothing of a checklist outside the reporting line; Arjun manages the joiner.
    assert (refused.status_code, problem_type(refused)) == (404, "not-found")
    assert (unseen.status_code, problem_type(unseen)) == (404, "not-found")
    assert done.status_code == 200, done.text
    body = done.json()
    assert (body["status"], body["note"], body["done_by"]["name"]) == (
        "done",
        "Lunch with the team.",
        "Arjun Mehta",
    )
    assert done.headers["etag"] == f'"{body["version"]}"'
    assert hr_done.status_code == 200
    # Arjun sees the joiner's HR task but may not act on it.
    other = await act(api, arjun, by_owner["hr"] | {"version": hr_done.json()["version"]}, "reopen")
    assert (other.status_code, problem_type(other)) == (403, "not-your-task")
    assert (
        value(
            company,
            "SELECT count(*) FROM audit.audit_log WHERE action = 'checklist_task.completed' "
            "AND entity_id = ANY(%s)",
            [by_owner["manager"]["id"], by_owner["hr"]["id"]],
        )
        == 2
    )


async def test_transitions_need_the_current_version(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    hr = await sign_in_as(api, "meera")
    person = await add_engineer(api, company, hr, company_app.state.clock.today())
    task = (await onboarding_of(api, hr, person["id"]))["tasks"][0]

    missing = await api.post(f"{V1}/onboarding/tasks/{task['id']}/complete", headers=hr, json={})
    stale = await act(api, hr, task | {"version": task["version"] + 1}, "complete")

    assert (missing.status_code, problem_type(missing)) == (428, "precondition-required")
    assert (stale.status_code, problem_type(stale)) == (412, "precondition-failed")


async def test_hr_skips_with_a_note_and_a_reopen_makes_the_checklist_active_again(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    hr = await sign_in_as(api, "meera")
    person = await add_engineer(api, company, hr, company_app.state.clock.today())
    checklist = await onboarding_of(api, hr, person["id"])
    arjun = await sign_in_as(api, "arjun")
    first, *rest = checklist["tasks"]

    not_hr = await act(api, arjun, first, "skip", {"note": "Not needed."})
    no_note = await act(api, hr, first, "skip", {})
    skipped = await act(api, hr, first, "skip", {"note": "Started remotely."})
    for task in rest:
        assert (await act(api, hr, task, "complete")).status_code == 200
    completed = await onboarding_of_any(api, hr, checklist["id"])
    reopened = await act(api, hr, skipped.json(), "reopen")
    active = await onboarding_of_any(api, hr, checklist["id"])

    assert (not_hr.status_code, problem_type(not_hr)) == (403, "not-your-task")
    assert (no_note.status_code, problem_type(no_note)) == (422, "validation-failed")
    assert (skipped.json()["status"], skipped.json()["note"]) == ("skipped", "Started remotely.")
    assert (completed["status"], completed["done"], completed["completed_at"] is not None) == (
        "completed",
        completed["total"],
        True,
    )
    assert reopened.status_code == 200
    assert (reopened.json()["status"], reopened.json()["note"]) == ("open", None)
    assert (active["status"], active["completed_at"]) == ("active", None)


async def onboarding_of_any(
    api: httpx.AsyncClient, headers: dict[str, str], checklist_id: str
) -> dict[str, Any]:
    response = await api.get(f"{V1}/onboarding/checklists/{checklist_id}", headers=headers)
    assert response.status_code == 200
    checklist: dict[str, Any] = response.json()
    return checklist


async def test_nobody_completes_by_hand_the_task_that_turns_a_sign_in_off(
    api: httpx.AsyncClient,
) -> None:
    hr = await sign_in_as(api, "meera")
    board = await api.get(
        f"{V1}/onboarding/checklists", headers=hr, params={"kind": "offboarding", "limit": 100}
    )
    revokes = [
        task
        for card in board.json()["items"]
        for task in (await onboarding_of_any(api, hr, card["id"]))["tasks"]
        if task["action"] == "revoke_access" and task["status"] == "open"
    ]
    revoke = revokes[0]

    response = await act(api, hr, revoke, "complete")

    assert (revoke["can_complete"], revoke["can_skip"]) == (False, False)
    assert (response.status_code, problem_type(response)) == (409, "task-state")


@pytest.mark.parametrize(
    ("persona", "sees_all"), [("priya", False), ("arjun", False), ("meera", True), ("kabir", True)]
)
async def test_the_board_shows_each_person_the_checklists_their_policy_allows(
    api: httpx.AsyncClient, company: Database, persona: str, sees_all: bool
) -> None:
    headers = await sign_in_as(api, persona)
    me = persona_principals(company.owner_url)[Persona(persona)].employee_id

    response = await api.get(
        f"{V1}/onboarding/checklists",
        headers=headers,
        params={"status": "active", "limit": 100},
    )

    assert response.status_code == 200
    cards = response.json()["items"]
    every = value(company, "SELECT count(*) FROM app.checklists WHERE status = 'active'")
    below = value(
        company,
        "SELECT count(*) FROM app.checklists c JOIN app.reporting_closure rc "
        "ON rc.descendant_id = c.employee_id WHERE rc.ancestor_id = %s AND c.status = 'active'",
        me,
    )
    assert len(cards) == (every if sees_all else below)
    assert [card["anchor_date"] for card in cards] == sorted(card["anchor_date"] for card in cards)
    assert all(0 <= card["done"] <= card["total"] for card in cards)


async def test_my_tasks_include_the_groups_i_belong_to(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    hr = await sign_in_as(api, "meera")
    person = await add_engineer(api, company, hr, company_app.state.clock.today())
    kabir = await sign_in_as(api, "kabir")

    hr_tasks = await api.get(f"{V1}/onboarding/tasks", headers=hr, params={"assignee": "me"})
    it_tasks = await api.get(f"{V1}/onboarding/tasks", headers=kabir)

    assert hr_tasks.status_code == it_tasks.status_code == 200
    mine = [task for task in hr_tasks.json() if task["employee"]["id"] == person["id"]]
    assert {task["owner_role"] for task in mine} == {"hr"}
    theirs = [task for task in it_tasks.json() if task["employee"]["id"] == person["id"]]
    assert {task["owner_role"] for task in theirs} == {"it"}
    assert all(task["checklist_id"] and task["kind"] == "onboarding" for task in mine + theirs)
    dues = [task["due_on"] for task in hr_tasks.json()]
    assert dues == sorted(dues)
