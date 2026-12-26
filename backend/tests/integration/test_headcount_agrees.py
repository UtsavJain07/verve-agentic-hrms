"""One headcount everywhere: a hire who starts later counts from their first day, on every surface.

The Command Center, the department and office lists, the assistant's `list_departments` tool and
Analytics' `headcount_monthly` all count the people employed on a day: joined on or before it, and
no last day on or before it. The seeded company holds one accepted offer awaiting its hire, with a
start date a few weeks after the anchor. Hiring it changes no count until that date (on the day
before it, every surface still counts as if the hire had not happened) and adds them to every
count from it; each day, every surface matches the same rule computed straight from the table.
"""

import datetime as dt
from typing import Final, LiteralString

import httpx
from fastapi import FastAPI

from testkit import sign_in_as
from testkit.analytics import analytics_sessions_on, run_raw
from testkit.databases import Database, fetch_all
from testkit.onboarding import hire
from testkit.rls import persona_principals, user_context
from testkit.tools import tool_context, tool_sessions
from verve.ai.tools import call_tool
from verve.modules.identity.schemas import Persona

V1: Final = "/api/v1"
AWAITING_HIRE: Final[LiteralString] = (
    "SELECT a.id::text, o.start_date, d.code, l.name FROM app.applications a "
    "JOIN app.offers o ON o.application_id = a.id "
    "JOIN app.departments d ON d.id = o.department_id "
    "JOIN app.locations l ON l.id = o.location_id "
    "WHERE o.status = 'accepted' AND a.employee_id IS NULL ORDER BY a.id LIMIT 1"
)
# The rule itself, on the table: the company, one department (by code) and one office, on a day,
# leaving out one person (the hire, once made).
EMPLOYED: Final[LiteralString] = (
    "SELECT count(*), count(*) FILTER (WHERE d.code = %s), count(*) FILTER (WHERE l.name = %s) "
    "FROM app.employees e JOIN app.departments d ON d.id = e.department_id "
    "JOIN app.locations l ON l.id = e.location_id "
    "WHERE e.join_date <= %s AND (e.exit_date IS NULL OR e.exit_date > %s) "
    "AND e.id IS DISTINCT FROM %s::uuid"
)
# This month's headcount per department and per office, on the executor's `app.today`.
THIS_MONTH: Final = (
    "SELECT {column}, sum(headcount)::integer FROM analytics.headcount_monthly "
    "WHERE month = date_trunc('month', current_setting('app.today')::date)::date "
    "GROUP BY {column}"
)


async def counts(
    api: httpx.AsyncClient, company: Database, day: dt.date, department: str, office: str
) -> dict[str, int]:
    """Every surface's count of the company, the department (by code) and the office, on `day`."""
    hr = await sign_in_as(api, "meera")
    summary = (await api.get(f"{V1}/dashboard/summary", headers=hr)).json()
    assert summary["as_of"] == day.isoformat()
    departments = (await api.get(f"{V1}/departments", headers=hr)).json()
    offices = (await api.get(f"{V1}/locations", headers=hr)).json()
    meera = persona_principals(company.owner_url)[Persona.MEERA]

    async with tool_sessions(company.app_url) as sessions:
        tool = await call_tool(tool_context(sessions, meera, today=day), "list_departments", {})
    assert tool.ok, tool.error
    async with analytics_sessions_on(company.app_url) as sessions:
        by_department = await run_raw(
            sessions, user_context(meera), THIS_MONTH.format(column="department"), today=day
        )
        by_office = await run_raw(
            sessions, user_context(meera), THIS_MONTH.format(column="location"), today=day
        )
    analytics_departments = {str(row[0]): int(row[1]) for row in by_department.rows}
    analytics_offices = {str(row[0]): int(row[1]) for row in by_office.rows}
    department_row = next(d for d in departments if d["code"] == department)

    return {
        "summary": summary["headcount"],
        "summary by department": next(
            item["headcount"]
            for item in summary["by_department"]
            if item["department"]["id"] == department_row["id"]
        ),
        "summary by office": next(
            item["headcount"]
            for item in summary["by_location"]
            if item["location"]["name"] == office
        ),
        "departments": department_row["headcount"],
        "offices": next(o["headcount"] for o in offices if o["name"] == office),
        "tool": next(d["headcount"] for d in tool.data["departments"] if d["code"] == department),
        "analytics": sum(analytics_departments.values()),
        "analytics by department": analytics_departments.get(department_row["name"], 0),
        "analytics by office": analytics_offices.get(office, 0),
        "joining": department_row["joining"],
        "joining today or later": sum(day["people"] for day in summary["joining"]),
    }


def agree(found: dict[str, int]) -> tuple[int, int, int]:
    """The company's, the department's and the office's one count, after checking every surface."""
    company = {found["summary"], found["analytics"]}
    department = {
        found["summary by department"],
        found["departments"],
        found["tool"],
        found["analytics by department"],
    }
    office = {found["summary by office"], found["offices"], found["analytics by office"]}
    assert (len(company), len(department), len(office)) == (1, 1, 1), found
    return company.pop(), department.pop(), office.pop()


def employed(
    company: Database, day: dt.date, department: str, office: str, leaving_out: str | None
) -> tuple[int, int, int]:
    """The rule computed on the table, without `leaving_out`."""
    ((total, in_department, in_office),) = fetch_all(
        company.owner_url, EMPLOYED, (department, office, day, day, leaving_out)
    )
    return total, in_department, in_office


async def test_a_later_start_counts_from_its_first_day_on_every_surface(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    clock = company_app.state.clock
    today: dt.date = clock.today()
    ((application, start, code, office),) = fetch_all(company.owner_url, AWAITING_HIRE)
    eve = start - dt.timedelta(days=1)
    assert eve > today, "the seeded offer starts after tomorrow"
    hr = await sign_in_as(api, "meera")

    before = await counts(api, company, today, code, office)
    hired = await hire(api, hr, application)
    assert hired.status_code == 201, hired.text
    ((person,),) = fetch_all(
        company.owner_url,
        "SELECT employee_id::text FROM app.applications WHERE id = %s",
        (application,),
    )
    after = await counts(api, company, today, code, office)
    clock.advance(eve - today)
    on_the_eve = await counts(api, company, eve, code, office)
    clock.advance(dt.timedelta(days=1))
    first_day = await counts(api, company, start, code, office)

    def without_the_hire(day: dt.date) -> tuple[int, int, int]:
        return employed(company, day, code, office, person)

    assert agree(before) == without_the_hire(today)
    assert agree(after) == without_the_hire(today)
    assert (after["joining"], after["joining today or later"]) == (1, 1)
    assert agree(on_the_eve) == without_the_hire(eve)
    assert tuple(n - 1 for n in agree(first_day)) == without_the_hire(start)
    assert (first_day["joining"], first_day["joining today or later"]) == (0, 0)
