"""The Command Center summary agrees with the seeded company, and follows hires."""

from datetime import date, timedelta
from typing import Any, LiteralString

import httpx
from fastapi import FastAPI

from testkit import sign_in_as
from testkit.databases import Database, fetch_all

V1 = "/api/v1"
JOINERS = (
    "SELECT id::text FROM app.employees "
    "WHERE status <> 'exited' AND join_date BETWEEN %s AND %s "
    "ORDER BY join_date DESC, lower(first_name || ' ' || last_name), id LIMIT 50"
)
BY_DEPARTMENT = (
    "SELECT d.id::text, count(e.id) FROM app.departments d "
    "LEFT JOIN app.employees e ON e.department_id = d.id AND e.status <> 'exited' "
    "GROUP BY d.id, d.name ORDER BY count(e.id) DESC, d.name"
)
BY_LOCATION = (
    "SELECT l.id::text, count(e.id) FROM app.locations l "
    "LEFT JOIN app.employees e ON e.location_id = l.id AND e.status <> 'exited' "
    "GROUP BY l.id, l.name ORDER BY count(e.id) DESC, l.name"
)


def rows(company: Database, query: LiteralString, *params: Any) -> list[tuple[Any, ...]]:
    return fetch_all(company.owner_url, query, params)


async def summary(api: httpx.AsyncClient, persona: str = "priya") -> dict[str, Any]:
    headers = await sign_in_as(api, persona)
    response = await api.get(f"{V1}/dashboard/summary", headers=headers)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def test_the_summary_matches_the_company(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    today: date = company_app.state.clock.today()

    body = await summary(api)

    count = "SELECT count(*) FROM app.employees WHERE status <> 'exited'"
    active = "SELECT count(*) FROM app.employees WHERE status = 'active'"
    assert body["as_of"] == today.isoformat()
    assert body["headcount"] == rows(company, count)[0][0]
    assert body["active"] == rows(company, active)[0][0]
    assert body["active"] < body["headcount"], "the seed has people serving notice"
    joiners = rows(company, JOINERS, today - timedelta(days=30), today)
    assert [card["id"] for card in body["joiners_last_30_days"]] == [row[0] for row in joiners]
    assert [
        (item["department"]["id"], item["headcount"]) for item in body["by_department"]
    ] == rows(company, BY_DEPARTMENT)
    assert [(item["location"]["id"], item["headcount"]) for item in body["by_location"]] == rows(
        company, BY_LOCATION
    )
    assert sum(item["headcount"] for item in body["by_department"]) == body["headcount"]
    assert sum(item["headcount"] for item in body["by_location"]) == body["headcount"]


async def test_a_hire_starting_today_leads_the_joiners_and_counts_at_once(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    today: date = company_app.state.clock.today()
    before = await summary(api, "meera")
    ((engineering,),) = rows(company, "SELECT id::text FROM app.departments WHERE code = 'ENG'")
    ((pune,),) = rows(company, "SELECT id::text FROM app.locations WHERE city = 'Pune'")
    hr = await sign_in_as(api, "meera")
    hire = {
        "first_name": "Zoya",
        "last_name": "Kapoor",
        "work_email": "zoya.kapoor@example.com",
        "title": "Data Engineer",
        "grade": "L4",
        "department_id": engineering,
        "location_id": pune,
        "employment_type": "full_time",
    }

    today_hire = await api.post(
        f"{V1}/people", headers=hr, json=hire | {"join_date": today.isoformat()}
    )
    future_hire = await api.post(
        f"{V1}/people",
        headers=hr,
        json=hire
        | {
            "work_email": "zoya.future@example.com",
            "join_date": (today + timedelta(days=1)).isoformat(),
        },
    )
    after = await summary(api, "meera")

    assert (today_hire.status_code, future_hire.status_code) == (201, 201)
    assert after["joiners_last_30_days"][0]["id"] == today_hire.json()["id"]
    joiner_ids = [card["id"] for card in after["joiners_last_30_days"]]
    assert future_hire.json()["id"] not in joiner_ids
    assert after["headcount"] == before["headcount"] + 2
    counts = {item["department"]["id"]: item["headcount"] for item in after["by_department"]}
    old_counts = {item["department"]["id"]: item["headcount"] for item in before["by_department"]}
    assert counts[engineering] == old_counts[engineering] + 2


async def test_every_role_reads_the_summary(api: httpx.AsyncClient) -> None:
    for persona in ("priya", "arjun", "meera", "kabir"):
        assert (await summary(api, persona))["headcount"] > 0
