"""The Command Center summary agrees with the seeded company, and follows hires.

Everyone counts while employed: joined on or before today, and no last day on or before it.
"""

from datetime import date, timedelta
from typing import Any, LiteralString

import httpx
from fastapi import FastAPI

from testkit import sign_in_as
from testkit.databases import Database, fetch_all

V1 = "/api/v1"
JOINERS = (
    "SELECT id::text FROM app.employees "
    "WHERE join_date BETWEEN %s AND %s AND (exit_date IS NULL OR exit_date > %s) "
    "ORDER BY join_date DESC, lower(first_name || ' ' || last_name), id LIMIT 50"
)
BY_DEPARTMENT = (
    "SELECT d.id::text, count(e.id) FROM app.departments d "
    "LEFT JOIN app.employees e ON e.department_id = d.id "
    "AND e.join_date <= %s AND (e.exit_date IS NULL OR e.exit_date > %s) "
    "GROUP BY d.id, d.name ORDER BY count(e.id) DESC, d.name"
)
BY_LOCATION = (
    "SELECT l.id::text, count(e.id) FROM app.locations l "
    "LEFT JOIN app.employees e ON e.location_id = l.id "
    "AND e.join_date <= %s AND (e.exit_date IS NULL OR e.exit_date > %s) "
    "GROUP BY l.id, l.name ORDER BY count(e.id) DESC, l.name"
)
EMPLOYED_COUNT = (
    "SELECT count(*) FROM app.employees "
    "WHERE join_date <= %s AND (exit_date IS NULL OR exit_date > %s)"
)
ACTIVE_COUNT = (
    "SELECT count(*) FROM app.employees "
    "WHERE status = 'active' AND join_date <= %s AND (exit_date IS NULL OR exit_date > %s)"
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

    assert body["as_of"] == today.isoformat()
    assert body["headcount"] == rows(company, EMPLOYED_COUNT, today, today)[0][0]
    assert body["active"] == rows(company, ACTIVE_COUNT, today, today)[0][0]
    assert body["active"] < body["headcount"], "the seed has people serving notice"
    joiners = rows(company, JOINERS, today - timedelta(days=30), today, today)
    assert [card["id"] for card in body["joiners_last_30_days"]] == [row[0] for row in joiners]
    assert body["joining"] == [], "the seed hires nobody who starts later"
    assert [
        (item["department"]["id"], item["headcount"]) for item in body["by_department"]
    ] == rows(company, BY_DEPARTMENT, today, today)
    assert [(item["location"]["id"], item["headcount"]) for item in body["by_location"]] == rows(
        company, BY_LOCATION, today, today
    )
    assert sum(item["headcount"] for item in body["by_department"]) == body["headcount"]
    assert sum(item["headcount"] for item in body["by_location"]) == body["headcount"]


async def test_a_hire_starting_today_counts_at_once_and_a_later_one_from_their_first_day(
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
    company_app.state.clock.advance(timedelta(days=1))
    next_day = await summary(api, "meera")

    assert (today_hire.status_code, future_hire.status_code) == (201, 201)
    assert after["joiners_last_30_days"][0]["id"] == today_hire.json()["id"]
    joiner_ids = [card["id"] for card in after["joiners_last_30_days"]]
    assert future_hire.json()["id"] not in joiner_ids
    tomorrow = (today + timedelta(days=1)).isoformat()
    assert after["joining"] == [{"day": tomorrow, "people": 1}]
    assert (after["headcount"], next_day["headcount"]) == (
        before["headcount"] + 1,
        before["headcount"] + 2,
    )
    assert next_day["joining"] == []
    assert next_day["joiners_last_30_days"][0]["id"] == future_hire.json()["id"]

    def engineering_count(body: dict[str, Any]) -> int:
        counts = {item["department"]["id"]: item["headcount"] for item in body["by_department"]}
        return counts[engineering]

    assert (engineering_count(after), engineering_count(next_day)) == (
        engineering_count(before) + 1,
        engineering_count(before) + 2,
    )


async def test_every_role_reads_the_summary(api: httpx.AsyncClient) -> None:
    for persona in ("priya", "arjun", "meera", "kabir"):
        assert (await summary(api, persona))["headcount"] > 0
