"""The org chart, departments and offices on the seeded company."""

import asyncio
import secrets
import uuid
from datetime import date, timedelta
from typing import Any, LiteralString

import httpx
import pytest
from fastapi import FastAPI

from testkit import AppRunner, SettingsMaker, bearer, sign_in_as
from testkit.databases import Database, fetch_all
from testkit.locks import change_in_progress, until_waiting_or_done
from verve.core.security import Principal, Role
from verve.main import create_app
from verve.modules.identity.personas import PERSONA_EMAILS
from verve.modules.identity.schemas import Persona
from verve.modules.org import service, structure
from verve.modules.org.schemas import DepartmentCreate, DepartmentUpdate, ExitRequest
from verve.modules.org.tiles import tile_color

V1 = "/api/v1"
PROBLEM = "urn:verve:problem:"
REPORTS = (
    "SELECT id::text FROM app.employees WHERE manager_id = %s AND status <> 'exited' "
    "ORDER BY lower(first_name || ' ' || last_name), id"
)


def rows(company: Database, query: LiteralString, *params: Any) -> list[tuple[Any, ...]]:
    return fetch_all(company.owner_url, query, params)


def value(company: Database, query: LiteralString, *params: Any) -> Any:
    ((result,),) = rows(company, query, *params)
    return result


def persona_id(company: Database, persona: Persona) -> str:
    query = "SELECT id::text FROM app.employees WHERE work_email = %s"
    return str(value(company, query, PERSONA_EMAILS[persona]))


def department(company: Database, code: str) -> tuple[str, int]:
    found = rows(company, "SELECT id::text, hue FROM app.departments WHERE code = %s", code)
    return found[0][0], found[0][1]


def a_leaver(company: Database) -> str:
    return str(value(company, "SELECT id FROM app.employees WHERE status = 'exited' LIMIT 1"))


def someone_on_notice(company: Database) -> tuple[str, date]:
    """A person serving notice, and their last day."""
    found = rows(
        company, "SELECT id::text, exit_date FROM app.employees WHERE status = 'notice' LIMIT 1"
    )
    return found[0][0], found[0][1]


def problem_type(response: httpx.Response) -> str:
    return str(response.json()["type"]).removeprefix(PROBLEM)


def check_tree(company: Database, node: dict[str, Any], level: int, depth: int) -> int:
    """Check a node against the database, and return how many people its subtree shows."""
    reports = [row[0] for row in rows(company, REPORTS, node["employee"]["id"])]
    if level == depth:
        assert node["children"] == []
        assert node["has_more"] is bool(reports)
        return 1
    assert [child["employee"]["id"] for child in node["children"]] == reports
    assert node["has_more"] is False
    for child in node["children"]:
        assert child["employee"]["manager"]["id"] == node["employee"]["id"]
    return 1 + sum(check_tree(company, child, level + 1, depth) for child in node["children"])


# The org chart.


async def test_the_chart_starts_at_the_top_and_goes_two_levels_down(
    api: httpx.AsyncClient, company: Database
) -> None:
    headers = await sign_in_as(api, "priya")
    top = value(company, "SELECT id::text FROM app.employees WHERE manager_id IS NULL")

    response = await api.get(f"{V1}/org/tree", headers=headers)

    assert response.status_code == 200
    tree = response.json()
    assert tree["employee"]["id"] == top
    assert tree["employee"]["manager"] is None
    check_tree(company, tree, 0, 2)


async def test_the_full_chart_shows_everyone_who_works_here(
    api: httpx.AsyncClient, company: Database
) -> None:
    headers = await sign_in_as(api, "meera")

    response = await api.get(f"{V1}/org/tree", headers=headers, params={"depth": 6})

    shown = check_tree(company, response.json(), 0, 6)
    assert shown == value(company, "SELECT count(*) FROM app.employees WHERE status <> 'exited'")


async def test_the_chart_can_start_at_anyone(api: httpx.AsyncClient, company: Database) -> None:
    headers = await sign_in_as(api, "priya")
    arjun = persona_id(company, Persona.ARJUN)

    response = await api.get(f"{V1}/org/tree", headers=headers, params={"root": arjun, "depth": 1})

    tree = response.json()
    assert tree["employee"]["id"] == arjun
    assert persona_id(company, Persona.PRIYA) in [c["employee"]["id"] for c in tree["children"]]
    check_tree(company, tree, 0, 1)


@pytest.mark.parametrize("depth", [0, 7, -1])
async def test_the_chart_depth_is_1_to_6(api: httpx.AsyncClient, depth: int) -> None:
    headers = await sign_in_as(api, "priya")

    response = await api.get(f"{V1}/org/tree", headers=headers, params={"depth": depth})

    assert (response.status_code, problem_type(response)) == (422, "validation-failed")


async def test_a_chart_of_nobody_or_a_leaver_is_not_found(
    api: httpx.AsyncClient, company: Database
) -> None:
    headers = await sign_in_as(api, "priya")

    for root in (str(uuid.uuid4()), a_leaver(company)):
        response = await api.get(f"{V1}/org/tree", headers=headers, params={"root": root})
        assert (response.status_code, problem_type(response)) == (404, "not-found")


async def test_an_org_without_people_has_no_chart(
    make_settings: SettingsMaker, run_app: AppRunner, database: Database
) -> None:
    app = create_app(make_settings(database_url=database.app_url))
    headers = bearer(app, Principal(user_id=uuid.uuid4(), employee_id=None, role=Role.EMPLOYEE))

    async with run_app(app) as client:
        response = await client.get(f"{V1}/org/tree", headers=headers)

    assert (response.status_code, problem_type(response)) == (404, "not-found")


# Departments.


async def test_departments_are_listed_by_name_with_heads_and_headcounts(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    headers = await sign_in_as(api, "priya")
    today = company_app.state.clock.today()

    response = await api.get(f"{V1}/departments", headers=headers)

    assert response.status_code == 200
    expected = rows(
        company,
        "SELECT d.id::text, d.name, d.code, d.head_employee_id::text, d.hue, d.version, "
        "(SELECT count(*) FROM app.employees e WHERE e.department_id = d.id "
        "AND e.join_date <= %s AND (e.exit_date IS NULL OR e.exit_date > %s)), "
        "(SELECT count(*) FROM app.employees e WHERE e.department_id = d.id "
        "AND e.join_date > %s AND e.status <> 'exited') "
        "FROM app.departments d ORDER BY d.name",
        today,
        today,
        today,
    )
    assert [
        (
            d["id"],
            d["name"],
            d["code"],
            d["head"]["id"],
            d["hue"],
            d["version"],
            d["headcount"],
            d["joining"],
        )
        for d in response.json()
    ] == expected


def new_department(**changes: Any) -> dict[str, Any]:
    return {"name": "Quality Assurance", "code": "qa", "hue": 2} | changes


async def test_hr_creates_a_department(api: httpx.AsyncClient, company: Database) -> None:
    hr = await sign_in_as(api, "meera")
    engineering, _ = department(company, "ENG")
    head = persona_id(company, Persona.ARJUN)

    response = await api.post(
        f"{V1}/departments",
        headers=hr,
        json=new_department(parent_id=engineering, head_employee_id=head),
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert (body["code"], body["parent_id"], body["head"]["id"]) == ("QA", engineering, head)
    assert (body["headcount"], body["joining"], body["version"]) == (0, 0, 1)
    assert response.headers["etag"] == '"1"'
    assert (
        value(company, "SELECT action FROM audit.audit_log WHERE entity_id = %s", body["id"])
        == "department.created"
    )


async def test_a_retried_department_create_with_the_same_key_creates_once(
    api: httpx.AsyncClient, company: Database
) -> None:
    hr = await sign_in_as(api, "meera") | {"Idempotency-Key": secrets.token_urlsafe(8)}

    first = await api.post(f"{V1}/departments", headers=hr, json=new_department())
    retry = await api.post(f"{V1}/departments", headers=hr, json=new_department())

    assert (first.status_code, retry.status_code) == (201, 201)
    assert retry.json() == first.json()
    assert retry.headers["idempotent-replayed"] == "true"
    assert value(company, "SELECT count(*) FROM app.departments WHERE code = 'QA'") == 1


async def test_a_department_code_is_unique(api: httpx.AsyncClient) -> None:
    hr = await sign_in_as(api, "meera")

    response = await api.post(f"{V1}/departments", headers=hr, json=new_department(code="eng"))

    assert (response.status_code, problem_type(response)) == (409, "conflict")
    assert "ENG" in response.json()["detail"]


@pytest.mark.parametrize(
    ("changes", "pointer"),
    [
        ({"parent_id": "00000000-0000-7000-8000-000000000000"}, "/body/parent_id"),
        ({"head_employee_id": "00000000-0000-7000-8000-000000000000"}, "/body/head_employee_id"),
        ({"code": "Q"}, "/body/code"),
        ({"code": "1QA"}, "/body/code"),
        ({"hue": 8}, "/body/hue"),
        ({"name": ""}, "/body/name"),
    ],
)
async def test_invalid_departments_are_refused(
    api: httpx.AsyncClient, changes: dict[str, Any], pointer: str
) -> None:
    hr = await sign_in_as(api, "meera")

    response = await api.post(f"{V1}/departments", headers=hr, json=new_department(**changes))

    assert (response.status_code, problem_type(response)) == (422, "validation-failed")
    assert [error["pointer"] for error in response.json()["errors"]] == [pointer]


async def test_a_leaver_cannot_head_a_department(api: httpx.AsyncClient, company: Database) -> None:
    hr = await sign_in_as(api, "meera")

    response = await api.post(
        f"{V1}/departments", headers=hr, json=new_department(head_employee_id=a_leaver(company))
    )

    assert response.status_code == 422


async def test_someone_leaving_cannot_head_a_department(
    api: httpx.AsyncClient, company: Database
) -> None:
    # Nobody who heads a department may leave, so a head on notice could never leave.
    hr = await sign_in_as(api, "meera")
    leaving, last_day = someone_on_notice(company)
    engineering, _ = department(company, "ENG")
    version = value(company, "SELECT version FROM app.departments WHERE id = %s", engineering)

    created = await api.post(
        f"{V1}/departments", headers=hr, json=new_department(head_employee_id=leaving)
    )
    updated = await api.patch(
        f"{V1}/departments/{engineering}",
        headers=hr | {"If-Match": f'"{version}"'},
        json={"head_employee_id": leaving},
    )

    for response in (created, updated):
        assert (response.status_code, problem_type(response)) == (422, "validation-failed")
        (error,) = response.json()["errors"]
        assert error["pointer"] == "/body/head_employee_id"
        assert f"last day {last_day.isoformat()}" in error["detail"]
    assert value(company, "SELECT count(*) FROM app.departments WHERE code = 'QA'") == 0
    head = "SELECT head_employee_id::text FROM app.departments WHERE id = %s"
    assert value(company, head, engineering) != leaving


async def test_a_department_update_needs_the_current_version(
    api: httpx.AsyncClient, company: Database
) -> None:
    hr = await sign_in_as(api, "meera")
    engineering, _ = department(company, "ENG")
    url = f"{V1}/departments/{engineering}"
    version = value(company, "SELECT version FROM app.departments WHERE id = %s", engineering)
    rename = {"name": "Engineering and Platform"}

    missing = await api.patch(url, headers=hr, json=rename)
    stale = await api.patch(url, headers=hr | {"If-Match": f'"{version + 1}"'}, json=rename)
    renamed = await api.patch(url, headers=hr | {"If-Match": f'"{version}"'}, json=rename)

    assert (missing.status_code, problem_type(missing)) == (428, "precondition-required")
    assert (stale.status_code, problem_type(stale)) == (412, "precondition-failed")
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Engineering and Platform"
    assert renamed.headers["etag"] == f'"{version + 1}"'
    assert rows(
        company,
        "SELECT action, before, after FROM audit.audit_log WHERE entity_id = %s",
        engineering,
    ) == [
        (
            "department.updated",
            {"name": "Engineering"},
            {"name": "Engineering and Platform"},
        )
    ]


async def test_a_department_update_that_changes_nothing_keeps_the_version(
    api: httpx.AsyncClient, company: Database
) -> None:
    hr = await sign_in_as(api, "meera")
    engineering, hue = department(company, "ENG")
    version = value(company, "SELECT version FROM app.departments WHERE id = %s", engineering)

    response = await api.patch(
        f"{V1}/departments/{engineering}",
        headers=hr | {"If-Match": f'"{version}"'},
        json={"name": "Engineering", "hue": hue},
    )

    assert response.status_code == 200
    assert response.json()["version"] == version
    audited = "SELECT count(*) FROM audit.audit_log WHERE entity_id = %s"
    assert value(company, audited, engineering) == 0


async def test_a_department_cannot_move_inside_itself(
    api: httpx.AsyncClient, company: Database
) -> None:
    hr = await sign_in_as(api, "meera")
    engineering, _ = department(company, "ENG")
    child = await api.post(
        f"{V1}/departments", headers=hr, json=new_department(parent_id=engineering)
    )
    version = value(company, "SELECT version FROM app.departments WHERE id = %s", engineering)

    for parent in (child.json()["id"], engineering):
        response = await api.patch(
            f"{V1}/departments/{engineering}",
            headers=hr | {"If-Match": f'"{version}"'},
            json={"parent_id": parent},
        )
        assert (response.status_code, problem_type(response)) == (422, "validation-failed")
        assert response.json()["errors"][0]["pointer"] == "/body/parent_id"


async def test_a_department_moves_and_changes_or_loses_its_head(
    api: httpx.AsyncClient, company: Database
) -> None:
    hr = await sign_in_as(api, "meera")
    engineering, _ = department(company, "ENG")
    child = (await api.post(f"{V1}/departments", headers=hr, json=new_department())).json()
    url = f"{V1}/departments/{child['id']}"
    arjun = persona_id(company, Persona.ARJUN)

    moved = await api.patch(
        url,
        headers=hr | {"If-Match": '"1"'},
        json={"parent_id": engineering, "head_employee_id": arjun},
    )
    cleared = await api.patch(
        url,
        headers=hr | {"If-Match": moved.headers["etag"]},
        json={"parent_id": None, "head_employee_id": None},
    )
    unknown_head = await api.patch(
        url,
        headers=hr | {"If-Match": cleared.headers["etag"]},
        json={"head_employee_id": a_leaver(company)},
    )
    null_name = await api.patch(
        url, headers=hr | {"If-Match": cleared.headers["etag"]}, json={"name": None}
    )

    assert (moved.json()["parent_id"], moved.json()["head"]["id"]) == (engineering, arjun)
    assert (cleared.json()["parent_id"], cleared.json()["head"]) == (None, None)
    assert unknown_head.status_code == 422
    assert unknown_head.json()["errors"][0]["pointer"] == "/body/head_employee_id"
    assert (null_name.status_code, problem_type(null_name)) == (422, "validation-failed")


async def test_a_new_colour_recolours_everyone_in_the_department(
    api: httpx.AsyncClient, company: Database
) -> None:
    hr = await sign_in_as(api, "meera")
    engineering, hue = department(company, "ENG")
    new_hue = (hue + 1) % 8
    version = value(company, "SELECT version FROM app.departments WHERE id = %s", engineering)

    response = await api.patch(
        f"{V1}/departments/{engineering}",
        headers=hr | {"If-Match": f'"{version}"'},
        json={"hue": new_hue},
    )

    assert response.status_code == 200
    assert response.json()["hue"] == new_hue
    people = rows(
        company, "SELECT code, tile_color FROM app.employees WHERE department_id = %s", engineering
    )
    assert people
    assert all(color == tile_color(new_hue, code) for code, color in people)
    priya = await api.get(f"{V1}/people/{persona_id(company, Persona.PRIYA)}", headers=hr)
    assert priya.json()["department"]["hue"] == new_hue


# Department changes that must take turns (see `testkit.locks`): Meera's first change is held
# open while the API makes the second.


async def test_a_department_move_waits_for_one_in_progress_and_sees_the_loop_they_make(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    # Each move is fine on its own: one puts QA under QB, the other QB under QA.
    hr = await sign_in_as(api, "meera")
    qa = (await api.post(f"{V1}/departments", headers=hr, json=new_department())).json()
    qb = (
        await api.post(
            f"{V1}/departments", headers=hr, json=new_department(name="Quality Bots", code="QB")
        )
    ).json()

    async with change_in_progress(company, Persona.MEERA, company_app.state.clock) as session:
        under_qb = DepartmentUpdate(parent_id=uuid.UUID(qb["id"]))
        await structure.update_department(
            session, uuid.UUID(qa["id"]), under_qb, frozenset({1}), company_app.state.clock.today()
        )
        move = asyncio.create_task(
            api.patch(
                f"{V1}/departments/{qb['id']}",
                headers=hr | {"If-Match": '"1"'},
                json={"parent_id": qa["id"]},
            )
        )
        await until_waiting_or_done(company, move)
    response = await move

    assert (response.status_code, problem_type(response)) == (422, "validation-failed")
    assert response.json()["errors"][0]["pointer"] == "/body/parent_id"
    assert rows(
        company,
        "SELECT code, parent_id::text FROM app.departments WHERE code IN ('QA', 'QB') "
        "ORDER BY code",
    ) == [("QA", qb["id"]), ("QB", None)]


async def test_naming_a_head_waits_for_their_exit_in_progress_and_sees_it(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    hr = await sign_in_as(api, "meera")
    priya = persona_id(company, Persona.PRIYA)
    last_day = company_app.state.clock.today() + timedelta(days=30)
    leaving = ExitRequest(exit_date=last_day, reason="Moving abroad")

    async with change_in_progress(company, Persona.MEERA, company_app.state.clock) as session:
        await service.exit_employee(session, uuid.UUID(priya), leaving)
        create = asyncio.create_task(
            api.post(f"{V1}/departments", headers=hr, json=new_department(head_employee_id=priya))
        )
        await until_waiting_or_done(company, create)
    response = await create

    assert (response.status_code, problem_type(response)) == (422, "validation-failed")
    assert response.json()["errors"][0]["pointer"] == "/body/head_employee_id"
    assert value(company, "SELECT count(*) FROM app.departments WHERE code = 'QA'") == 0


async def test_an_exit_waits_for_a_head_being_named_and_sees_it(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    hr = await sign_in_as(api, "meera")
    priya = persona_id(company, Persona.PRIYA)
    headed = DepartmentCreate(
        name="Quality Assurance", code="QA", hue=2, head_employee_id=uuid.UUID(priya)
    )
    today = company_app.state.clock.today()

    async with change_in_progress(company, Persona.MEERA, company_app.state.clock) as session:
        await structure.create_department(session, headed, today)
        leave = asyncio.create_task(
            api.post(
                f"{V1}/people/{priya}/exit",
                headers=hr,
                json={"exit_date": today.isoformat(), "reason": "Resigned"},
            )
        )
        await until_waiting_or_done(company, leave)
    response = await leave

    assert (response.status_code, problem_type(response)) == (409, "heads-department")
    assert value(company, "SELECT status FROM app.employees WHERE id = %s", priya) == "active"


async def test_updating_an_unknown_department_is_not_found(api: httpx.AsyncClient) -> None:
    hr = await sign_in_as(api, "meera")

    response = await api.patch(
        f"{V1}/departments/{uuid.uuid4()}", headers=hr | {"If-Match": '"1"'}, json={"name": "X"}
    )

    assert (response.status_code, problem_type(response)) == (404, "not-found")


# Offices.


async def test_offices_are_listed_by_name_with_headcounts(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    headers = await sign_in_as(api, "priya")
    today = company_app.state.clock.today()

    response = await api.get(f"{V1}/locations", headers=headers)

    expected = rows(
        company,
        "SELECT l.id::text, l.name, l.city, l.state_code, l.timezone, "
        "(SELECT count(*) FROM app.employees e WHERE e.location_id = l.id "
        "AND e.join_date <= %s AND (e.exit_date IS NULL OR e.exit_date > %s)) "
        "FROM app.locations l ORDER BY l.name",
        today,
        today,
    )
    assert [
        (o["id"], o["name"], o["city"], o["state_code"], o["timezone"], o["headcount"])
        for o in response.json()
    ] == expected


def new_office(**changes: Any) -> dict[str, Any]:
    return {
        "name": "Hyderabad Office",
        "city": "Hyderabad",
        "state_code": "TG",
        "timezone": "Asia/Kolkata",
    } | changes


async def test_hr_opens_an_office(api: httpx.AsyncClient, company: Database) -> None:
    hr = await sign_in_as(api, "rohan") | {"Idempotency-Key": secrets.token_urlsafe(8)}

    first = await api.post(f"{V1}/locations", headers=hr, json=new_office())
    retry = await api.post(f"{V1}/locations", headers=hr, json=new_office())

    assert first.status_code == 201, first.text
    assert first.json() | {"id": None} == new_office() | {"id": None, "headcount": 0}
    assert retry.json() == first.json()
    assert value(company, "SELECT count(*) FROM app.locations WHERE city = 'Hyderabad'") == 1
    action = "SELECT action FROM audit.audit_log WHERE entity_id = %s"
    assert value(company, action, first.json()["id"]) == "location.created"


@pytest.mark.parametrize(
    ("changes", "pointer"),
    [
        ({"timezone": "Mars/Olympus"}, "/body/timezone"),
        ({"timezone": "../etc"}, "/body/timezone"),
        ({"state_code": "tg"}, "/body/state_code"),
        ({"state_code": "TEL"}, "/body/state_code"),
        ({"city": " "}, "/body/city"),
    ],
)
async def test_invalid_offices_are_refused(
    api: httpx.AsyncClient, changes: dict[str, Any], pointer: str
) -> None:
    hr = await sign_in_as(api, "rohan")

    response = await api.post(f"{V1}/locations", headers=hr, json=new_office(**changes))

    assert (response.status_code, problem_type(response)) == (422, "validation-failed")
    assert [error["pointer"] for error in response.json()["errors"]] == [pointer]


@pytest.mark.parametrize("persona", ["priya", "arjun"])
async def test_only_hr_and_admins_change_the_structure(
    api: httpx.AsyncClient, company: Database, persona: str
) -> None:
    headers = await sign_in_as(api, persona)
    engineering, _ = department(company, "ENG")

    responses = [
        await api.post(f"{V1}/departments", headers=headers, json=new_department()),
        await api.patch(
            f"{V1}/departments/{engineering}", headers=headers | {"If-Match": '"1"'}, json={}
        ),
        await api.post(f"{V1}/locations", headers=headers, json=new_office()),
    ]

    assert [response.status_code for response in responses] == [403, 403, 403]
