"""Checklist templates through the API: HR and admins list, add and edit them and their tasks."""

from typing import Any, LiteralString

import httpx
import pytest

from testkit import sign_in_as
from testkit.databases import Database, fetch_all

V1 = "/api/v1"
PROBLEM = "urn:verve:problem:"
SEEDED = ["Everyone joining", "Engineering joiners", "Interns", "Everyone leaving"]


def value(company: Database, query: LiteralString, *params: Any) -> Any:
    ((found,),) = fetch_all(company.owner_url, query, params)
    return found


def problem_type(response: httpx.Response) -> str:
    return str(response.json()["type"]).removeprefix(PROBLEM)


def etag(response: httpx.Response) -> dict[str, str]:
    return {"If-Match": response.headers["etag"]}


async def new_template(
    api: httpx.AsyncClient, headers: dict[str, str], kind: str = "offboarding"
) -> httpx.Response:
    response = await api.post(
        f"{V1}/onboarding/templates",
        headers=headers,
        json={"kind": kind, "name": "Contract leavers", "employment_type": "contract"},
    )
    assert response.status_code == 201, response.text
    return response


async def test_the_seeded_templates_are_listed_onboarding_first(api: httpx.AsyncClient) -> None:
    response = await api.get(f"{V1}/onboarding/templates", headers=await sign_in_as(api, "kabir"))

    assert response.status_code == 200
    templates = response.json()
    assert [template["name"] for template in templates] == SEEDED
    leaving = templates[-1]
    revoke = [task for task in leaving["tasks"] if task["action"] == "revoke_access"]
    assert [(task["owner_role"], task["due_offset_days"]) for task in revoke] == [("it", 1)]
    assert templates[1]["department"]["name"]
    assert [task["sort_order"] for task in leaving["tasks"]] == list(range(len(leaving["tasks"])))


@pytest.mark.parametrize("persona", ["priya", "arjun"])
async def test_only_hr_and_admins_edit_templates(api: httpx.AsyncClient, persona: str) -> None:
    headers = await sign_in_as(api, persona)

    listed = await api.get(f"{V1}/onboarding/templates", headers=headers)
    added = await api.post(
        f"{V1}/onboarding/templates", headers=headers, json={"kind": "onboarding", "name": "Mine"}
    )

    assert (listed.status_code, problem_type(listed)) == (403, "forbidden")
    assert (added.status_code, problem_type(added)) == (403, "forbidden")


async def test_a_template_is_added_renamed_and_turned_off(
    api: httpx.AsyncClient, company: Database
) -> None:
    hr = await sign_in_as(api, "meera")

    created = await new_template(api, hr)
    template = created.json()
    again = await api.post(
        f"{V1}/onboarding/templates",
        headers=hr,
        json={"kind": "offboarding", "name": "Other name", "employment_type": "contract"},
    )
    renamed = await api.patch(
        f"{V1}/onboarding/templates/{template['id']}",
        headers=hr | etag(created),
        json={"name": "Fixed-term leavers", "active": False},
    )
    stale = await api.patch(
        f"{V1}/onboarding/templates/{template['id']}",
        headers=hr | etag(created),
        json={"active": True},
    )

    assert created.headers["etag"] == f'"{template["version"]}"'
    assert (template["active"], template["tasks"], template["department"]) == (True, [], None)
    assert (again.status_code, problem_type(again)) == (409, "template-exists")
    assert renamed.status_code == 200
    assert (renamed.json()["name"], renamed.json()["active"]) == ("Fixed-term leavers", False)
    assert (stale.status_code, problem_type(stale)) == (412, "precondition-failed")
    actions = fetch_all(
        company.owner_url,
        "SELECT action FROM audit.audit_log WHERE entity_id = %s ORDER BY seq",
        (template["id"],),
    )
    assert actions == [("checklist_template.created",), ("checklist_template.updated",)]


async def test_template_tasks_are_added_changed_and_removed(api: httpx.AsyncClient) -> None:
    hr = await sign_in_as(api, "meera")
    template = (await new_template(api, hr)).json()
    tasks_url = f"{V1}/onboarding/templates/{template['id']}/tasks"

    first = await api.post(
        tasks_url,
        headers=hr,
        json={"title": "Return the badge", "owner_role": "employee", "due_offset_days": 0},
    )
    second = await api.post(
        tasks_url,
        headers=hr,
        json={
            "title": "Turn off the sign-in",
            "owner_role": "it",
            "due_offset_days": 1,
            "action": "revoke_access",
        },
    )
    changed = await api.patch(
        f"{V1}/onboarding/template-tasks/{first.json()['id']}",
        headers=hr | etag(first),
        json={"due_offset_days": -2, "description": "At the front desk."},
    )
    removed = await api.delete(f"{V1}/onboarding/template-tasks/{first.json()['id']}", headers=hr)
    listed = await api.get(f"{V1}/onboarding/templates", headers=hr)

    assert (first.status_code, second.status_code) == (201, 201)
    assert (first.json()["sort_order"], second.json()["sort_order"]) == (0, 1)
    assert first.headers["etag"] == f'"{first.json()["version"]}"'
    assert changed.status_code == 200
    assert (changed.json()["due_offset_days"], changed.json()["description"]) == (
        -2,
        "At the front desk.",
    )
    assert removed.status_code == 204
    (ours,) = [found for found in listed.json() if found["id"] == template["id"]]
    assert [task["title"] for task in ours["tasks"]] == ["Turn off the sign-in"]


@pytest.mark.parametrize(
    ("kind", "task", "pointer"),
    [
        (
            "onboarding",
            {"owner_role": "it", "due_offset_days": 1, "action": "revoke_access"},
            "/body/action",
        ),
        (
            "offboarding",
            {"owner_role": "hr", "due_offset_days": 1, "action": "revoke_access"},
            "/body/owner_role",
        ),
        ("offboarding", {"owner_role": "hr", "due_offset_days": 181}, "/body/due_offset_days"),
        ("offboarding", {"owner_role": "hr", "due_offset_days": -91}, "/body/due_offset_days"),
    ],
)
async def test_tasks_that_break_a_template_rule_are_refused(
    api: httpx.AsyncClient, kind: str, task: dict[str, Any], pointer: str
) -> None:
    hr = await sign_in_as(api, "meera")
    template = (await new_template(api, hr, kind)).json()

    response = await api.post(
        f"{V1}/onboarding/templates/{template['id']}/tasks",
        headers=hr,
        json={"title": "Probe task"} | task,
    )

    assert (response.status_code, problem_type(response)) == (422, "template-invalid")
    assert pointer in [error["pointer"] for error in response.json()["errors"]]


async def test_a_template_turns_a_sign_in_off_once_at_most(api: httpx.AsyncClient) -> None:
    hr = await sign_in_as(api, "meera")
    template = (await new_template(api, hr)).json()
    revoke = {
        "title": "Turn off the sign-in",
        "owner_role": "it",
        "due_offset_days": 1,
        "action": "revoke_access",
    }
    url = f"{V1}/onboarding/templates/{template['id']}/tasks"

    first = await api.post(url, headers=hr, json=revoke)
    second = await api.post(url, headers=hr, json=revoke)

    assert first.status_code == 201
    assert (second.status_code, problem_type(second)) == (422, "template-invalid")


async def test_a_removed_template_task_stays_in_the_checklists_made_from_it(
    api: httpx.AsyncClient, company: Database
) -> None:
    hr = await sign_in_as(api, "meera")
    copied = value(
        company,
        "SELECT template_task_id FROM app.checklist_tasks WHERE template_task_id IS NOT NULL "
        "ORDER BY id LIMIT 1",
    )
    copies = fetch_all(
        company.owner_url,
        "SELECT id, title FROM app.checklist_tasks WHERE template_task_id = %s ORDER BY id",
        (copied,),
    )

    response = await api.delete(f"{V1}/onboarding/template-tasks/{copied}", headers=hr)

    assert response.status_code == 204
    kept = fetch_all(
        company.owner_url,
        "SELECT id, title, template_task_id FROM app.checklist_tasks WHERE id = ANY(%s) "
        "ORDER BY id",
        ([task_id for task_id, _ in copies],),
    )
    assert copies
    assert kept == [(task_id, title, None) for task_id, title in copies]
