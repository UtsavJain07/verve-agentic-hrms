"""Goals and key results: who sets and changes them, progress worked out on read, the audit."""

from datetime import date
from typing import Any, Final

import httpx
from fastapi import FastAPI

from testkit import bearer, sign_in_as
from testkit.databases import Database, fetch_all
from testkit.people import someone
from testkit.rls import persona_principals
from testkit.talent import one, talent_rows
from verve.modules.identity.schemas import Persona

PERFORMANCE: Final = "/api/v1/performance"
PROBLEM: Final = "urn:verve:problem:"


def actions(company: Database, entity_ids: list[str]) -> list[str]:
    """The audit actions about the given records, oldest first."""
    found = fetch_all(
        company.owner_url,
        "SELECT action FROM audit.audit_log WHERE entity_id::text = ANY(%s) ORDER BY seq",
        (entity_ids,),
    )
    return [action for (action,) in found]


async def all_pages(
    api: httpx.AsyncClient, headers: dict[str, str], **params: Any
) -> list[dict[str, Any]]:
    """Every goal of a listing, page by page."""
    items: list[dict[str, Any]] = []
    cursor = None
    while True:
        page = await api.get(
            f"{PERFORMANCE}/goals",
            headers=headers,
            params=params | ({"cursor": cursor} if cursor else {}),
        )
        assert page.status_code == 200, page.text
        items += page.json()["items"]
        cursor = page.json()["next_cursor"]
        if cursor is None:
            return items


async def test_someone_sets_a_goal_adds_key_results_and_checks_in(
    api: httpx.AsyncClient, company: Database
) -> None:
    priya = await sign_in_as(api, "priya")
    cycle = talent_rows(company.owner_url, persona_principals(company.owner_url)).active_cycle

    created = await api.post(
        f"{PERFORMANCE}/goals",
        headers=priya,
        json={
            "title": "Write the onboarding guide",
            "cycle_id": str(cycle),
            "due_on": "2026-12-31",
        },
    )
    goal = created.json()["id"]
    pages = await api.post(
        f"{PERFORMANCE}/goals/{goal}/key-results",
        headers=priya,
        json={"title": "Pages written", "start_value": "0", "target_value": "8", "unit": "pages"},
    )
    reviews = await api.post(
        f"{PERFORMANCE}/goals/{goal}/key-results",
        headers=priya,
        json={"title": "Reviews from new joiners", "start_value": "0", "target_value": "3"},
    )
    checked = await api.patch(
        f"{PERFORMANCE}/key-results/{pages.json()['id']}",
        headers=priya | {"If-Match": pages.headers["etag"]},
        json={"current_value": "1"},
    )
    read = await api.get(f"{PERFORMANCE}/goals/{goal}", headers=priya)

    assert (created.status_code, created.headers["etag"]) == (201, '"1"')
    body = created.json()
    assert (body["employee"]["name"], body["status"], body["progress"]) == (
        "Priya Nair",
        "active",
        "0.0",
    )
    assert (body["key_results"], body["can_edit"]) == ([], True)
    assert (pages.status_code, reviews.status_code) == (201, 201)
    assert [pages.json()["sort_order"], reviews.json()["sort_order"]] == [0, 1]
    assert pages.json()["current_value"] == "0.00"
    assert (checked.status_code, checked.json()["progress"]) == (200, "12.5")
    assert checked.headers["etag"] == '"2"'
    # The mean of 12.5 and 0.0, rounded once.
    assert read.json()["progress"] == "6.3"
    assert [result["title"] for result in read.json()["key_results"]] == [
        "Pages written",
        "Reviews from new joiners",
    ]
    assert actions(company, [goal, pages.json()["id"], reviews.json()["id"]]) == [
        "goal.created",
        "key_result.created",
        "key_result.created",
        "key_result.updated",
    ]


async def test_managers_set_goals_below_them_hr_for_anyone_and_admins_only_read(
    api: httpx.AsyncClient, company: Database
) -> None:
    people = persona_principals(company.owner_url)
    priya, arjun = str(people[Persona.PRIYA].employee_id), str(people[Persona.ARJUN].employee_id)
    goal = {"title": "Lead the design review"}

    by_manager = await api.post(
        f"{PERFORMANCE}/goals",
        headers=await sign_in_as(api, "arjun"),
        json=goal | {"employee_id": priya},
    )
    by_report = await api.post(
        f"{PERFORMANCE}/goals",
        headers=await sign_in_as(api, "priya"),
        json=goal | {"employee_id": arjun},
    )
    by_hr = await api.post(
        f"{PERFORMANCE}/goals",
        headers=await sign_in_as(api, "meera"),
        json=goal | {"employee_id": priya},
    )
    admin = await sign_in_as(api, "kabir")
    by_admin = await api.post(
        f"{PERFORMANCE}/goals", headers=admin, json=goal | {"employee_id": priya}
    )
    seen_by_admin = await api.get(f"{PERFORMANCE}/goals/{by_manager.json()['id']}", headers=admin)
    changed_by_admin = await api.patch(
        f"{PERFORMANCE}/goals/{by_manager.json()['id']}",
        headers=admin | {"If-Match": '"1"'},
        json={"status": "dropped"},
    )

    assert (by_manager.status_code, by_hr.status_code) == (201, 201)
    assert by_manager.json()["employee"]["id"] == priya
    created_by = one(
        company.owner_url,
        "SELECT created_by FROM app.goals WHERE id = %s",
        (by_manager.json()["id"],),
    )
    assert created_by == people[Persona.ARJUN].user_id
    for refused in (by_report, by_admin, changed_by_admin):
        assert (refused.status_code, refused.json()["type"]) == (403, f"{PROBLEM}forbidden")
    assert (seen_by_admin.status_code, seen_by_admin.json()["can_edit"]) == (200, False)


async def test_goals_only_for_people_still_here(api: httpx.AsyncClient, company: Database) -> None:
    hr = await sign_in_as(api, "meera")
    leaver = one(company.owner_url, "SELECT id FROM app.employees WHERE status = 'exited' LIMIT 1")
    goal = {"title": "Hand over the accounts"}

    for_a_leaver = await api.post(
        f"{PERFORMANCE}/goals", headers=hr, json=goal | {"employee_id": str(leaver)}
    )
    for_nobody = await api.post(
        f"{PERFORMANCE}/goals",
        headers=hr,
        json=goal | {"employee_id": "00000000-0000-7000-8000-000000000000"},
    )
    in_no_cycle = await api.post(
        f"{PERFORMANCE}/goals",
        headers=hr,
        json=goal | {"cycle_id": "00000000-0000-7000-8000-000000000000"},
    )

    for refused, pointer in (
        (for_a_leaver, "/body/employee_id"),
        (for_nobody, "/body/employee_id"),
        (in_no_cycle, "/body/cycle_id"),
    ):
        assert refused.status_code == 422, refused.text
        assert refused.json()["errors"][0]["pointer"] == pointer


async def test_someone_elses_goal_is_not_found_and_edits_need_the_version_read(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    people = persona_principals(company.owner_url)
    goal = talent_rows(company.owner_url, people).priya_goal
    stranger = someone(
        company.owner_url,
        "u.role = 'employee' AND NOT EXISTS (SELECT 1 FROM app.reporting_closure c "
        "WHERE c.ancestor_id = e.id AND c.depth > 0) AND e.id <> %s",
        (people[Persona.PRIYA].employee_id,),
    )
    outsider = bearer(company_app, stranger)
    priya = await sign_in_as(api, "priya")
    url = f"{PERFORMANCE}/goals/{goal}"
    version = one(company.owner_url, "SELECT version FROM app.goals WHERE id = %s", (goal,))

    hidden = await api.get(url, headers=outsider)
    hidden_edit = await api.patch(
        url, headers=outsider | {"If-Match": f'"{version}"'}, json={"title": "Not mine"}
    )
    unversioned = await api.patch(url, headers=priya, json={"title": "A clearer title"})
    stale = await api.patch(
        url, headers=priya | {"If-Match": f'"{version + 1}"'}, json={"title": "A clearer title"}
    )
    cleared = await api.patch(
        url,
        headers=priya | {"If-Match": f'"{version}"'},
        json={"title": "A clearer title", "description": None, "due_on": None, "status": "dropped"},
    )

    assert (hidden.status_code, hidden_edit.status_code) == (404, 404)
    assert unversioned.status_code == 428
    assert stale.status_code == 412
    assert cleared.status_code == 200, cleared.text
    assert (cleared.json()["description"], cleared.json()["due_on"]) == (None, None)
    assert cleared.json()["status"] == "dropped"
    assert cleared.json()["key_results"] != []
    ((before, after),) = fetch_all(
        company.owner_url,
        "SELECT before, after FROM audit.audit_log "
        "WHERE entity_id = %s AND action = 'goal.updated'",
        (goal,),
    )
    assert after["title"] == "A clearer title"
    assert set(before) == set(after)


async def test_a_key_result_keeps_its_target_away_from_its_start(
    api: httpx.AsyncClient, company: Database
) -> None:
    rows = talent_rows(company.owner_url, persona_principals(company.owner_url))
    priya = await sign_in_as(api, "priya")
    start, version = fetch_all(
        company.owner_url,
        "SELECT start_value, version FROM app.key_results WHERE id = %s",
        (rows.priya_key_result,),
    )[0]

    created = await api.post(
        f"{PERFORMANCE}/goals/{rows.priya_goal}/key-results",
        headers=priya,
        json={"title": "Going nowhere", "start_value": "5", "target_value": "5"},
    )
    changed = await api.patch(
        f"{PERFORMANCE}/key-results/{rows.priya_key_result}",
        headers=priya | {"If-Match": f'"{version}"'},
        json={"target_value": str(start)},
    )

    assert created.status_code == 422
    assert (changed.status_code, changed.json()["errors"][0]["pointer"]) == (
        422,
        "/body/target_value",
    )


async def test_goals_are_listed_mine_by_default_or_for_the_team_soonest_due_first(
    api: httpx.AsyncClient, company: Database
) -> None:
    people = persona_principals(company.owner_url)
    arjun = people[Persona.ARJUN].employee_id
    headers = await sign_in_as(api, "arjun")

    mine = await all_pages(api, headers, limit=2)
    team = await all_pages(api, headers, scope="team", limit=10)
    everyone = await all_pages(api, await sign_in_as(api, "meera"), scope="all", limit=100)
    arjuns_seen_by_priya = await all_pages(api, await sign_in_as(api, "priya"), employee=str(arjun))

    assert {goal["employee"]["id"] for goal in mine} == {str(arjun)}
    below = {
        str(employee)
        for (employee,) in fetch_all(
            company.owner_url,
            "SELECT descendant_id FROM app.reporting_closure WHERE ancestor_id = %s AND depth > 0",
            (arjun,),
        )
    }
    assert {goal["employee"]["id"] for goal in team} <= below
    assert len(team) == one(
        company.owner_url,
        "SELECT count(*) FROM app.goals WHERE employee_id IN (SELECT descendant_id FROM "
        "app.reporting_closure WHERE ancestor_id = %s AND depth > 0)",
        (arjun,),
    )
    assert len(everyone) == one(company.owner_url, "SELECT count(*) FROM app.goals")
    due = [(goal["due_on"] or date.max.isoformat(), goal["id"]) for goal in everyone]
    assert due == sorted(due)
    assert arjuns_seen_by_priya == []
