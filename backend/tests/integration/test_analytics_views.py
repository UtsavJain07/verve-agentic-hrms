"""The analytics views on the seeded company: the catalogue's examples and the dev set's SQL run.

Every statement goes straight to the executor (the validator has its own tests), for a person
whose role may use the views it reads, and must return rows of the columns the catalogue names.
"""

import datetime as dt
import json
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Final

import psycopg
import pytest

from testkit.analytics import analytics_sessions_on, owner_rows, run_raw
from testkit.databases import Database, Roles, copy_database, drop_database
from testkit.rls import persona_principals, user_context
from verve.ai.analytics.catalogue import Catalogue
from verve.core.db import libpq_url
from verve.core.security import Principal, Role
from verve.modules.identity.schemas import Persona

CATALOGUE: Final = Catalogue.load()
DEV_SET: Final = (
    Path(__file__).resolve().parents[3] / "evals" / "datasets" / "text2sql" / "dev.jsonl"
)
EXAMPLES: Final = [
    (view.name, number, example.sql)
    for view in CATALOGUE.views
    for number, example in enumerate(view.examples, start=1)
]
BY_ROLE: Final = {Role.HR: Persona.MEERA, Role.ADMIN: Persona.KABIR, Role.MANAGER: Persona.ARJUN}


@pytest.fixture(scope="module")
def seeded(admin_url: str, roles: Roles, company_template: Database) -> Iterator[Database]:
    copy = copy_database(admin_url, roles, company_template.name)
    try:
        yield copy
    finally:
        drop_database(admin_url, copy.name)


@pytest.fixture(scope="module")
def people(seeded: Database) -> dict[Persona, Principal]:
    return persona_principals(seeded.owner_url)


@pytest.mark.parametrize(("view", "number", "sql"), EXAMPLES, ids=lambda value: str(value)[:24])
async def test_every_catalogue_example_runs_and_answers(
    seeded: Database, people: dict[Persona, Principal], view: str, number: int, sql: str
) -> None:
    found = CATALOGUE.view(view)
    assert found is not None
    asker = people[BY_ROLE[found.roles[0]]]
    async with analytics_sessions_on(seeded.app_url) as sessions:
        result = await run_raw(sessions, user_context(asker), sql)

    assert result.row_count > 0, f"{view} example {number}"
    for column in result.columns:
        listed = found.column(column.name)
        if listed is not None:
            assert column.kind is listed.type, f"{view}.{column.name}"


def test_the_dev_set_names_seeded_personas() -> None:
    items = [json.loads(line) for line in DEV_SET.read_text(encoding="utf-8").splitlines()]

    assert {item["persona"] for item in items} <= {persona.value for persona in Persona}


@pytest.mark.parametrize("line", range(10))
async def test_every_dev_gold_statement_runs_for_its_persona(
    seeded: Database, people: dict[Persona, Principal], line: int
) -> None:
    items = [json.loads(text) for text in DEV_SET.read_text(encoding="utf-8").splitlines()]
    if line >= len(items):
        pytest.skip("the dev set has fewer items")
    item = items[line]
    async with analytics_sessions_on(seeded.app_url) as sessions:
        result = await run_raw(
            sessions, user_context(people[Persona(item["persona"])]), item["gold_sql"]
        )

    assert result.row_count > 0, item["id"]


async def test_leave_days_add_up_to_each_persons_approved_requests(
    seeded: Database, people: dict[Persona, Principal]
) -> None:
    # A person's approved requests never overlap, so their days add up per person.
    requested = {
        str(employee): float(days)
        for employee, days in owner_rows(
            seeded.owner_url,
            "SELECT employee_id, sum(days) FROM app.leave_requests "
            "WHERE status = 'approved' GROUP BY employee_id",
        )
    }
    async with analytics_sessions_on(seeded.app_url) as sessions:
        taken = await run_raw(
            sessions,
            user_context(people[Persona.MEERA]),
            "SELECT employee_id, sum(amount) AS days FROM analytics.leave_daily "
            "GROUP BY employee_id",
        )

    assert requested
    assert {str(row[0]): row[1] for row in taken.rows} == requested


async def test_a_holiday_inside_leave_is_no_day_of_it_and_an_optional_one_is(
    company: Database,
) -> None:
    request, employee, office, (holiday, optional) = _whole_leave_days(company.owner_url)
    with psycopg.connect(libpq_url(company.owner_url)) as conn:
        for day, is_optional in ((holiday, False), (optional, True)):
            conn.execute(
                "INSERT INTO app.holidays (location_id, date, name, optional, created_at, "
                "updated_at, version) VALUES (%s, %s, 'Office day off', %s, now(), now(), 1)",
                (office, day, is_optional),
            )
        # The leave module would have counted one day fewer with the holiday in place.
        conn.execute("UPDATE app.leave_requests SET days = days - 1 WHERE id = %s", (request,))
    expected = owner_rows(
        company.owner_url,
        "SELECT sum(days) FROM app.leave_requests "
        "WHERE employee_id = %(employee)s AND status = 'approved'",
        {"employee": employee},
    )[0][0]
    meera = persona_principals(company.owner_url)[Persona.MEERA]
    async with analytics_sessions_on(company.app_url) as sessions:
        taken = await run_raw(
            sessions,
            user_context(meera),
            "SELECT sum(amount) AS days FROM analytics.leave_daily "  # noqa: S608 - a seeded id
            f"WHERE employee_id = '{employee}'",
        )

    assert taken.rows[0][0] == float(expected)


def _whole_leave_days(
    owner_url: str,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, tuple[dt.date, dt.date]]:
    """Return an approved request with two whole working days of leave and no holiday on them."""
    rows = owner_rows(
        owner_url,
        "SELECT r.id, r.employee_id, e.location_id, r.start_date, r.end_date, "
        "r.start_half, r.end_half FROM app.leave_requests r "
        "JOIN app.employees e ON e.id = r.employee_id "
        "WHERE r.status = 'approved' ORDER BY r.start_date, r.id",
    )
    for request, employee, office, start, end, start_half, end_half in rows:
        off = {
            row[0]
            for row in owner_rows(
                owner_url,
                "SELECT date FROM app.holidays WHERE location_id = %(office)s",
                {"office": office},
            )
        }
        whole = [
            start + dt.timedelta(days=offset)
            for offset in range((end - start).days + 1)
            if (start + dt.timedelta(days=offset)).weekday() < 5
            and start + dt.timedelta(days=offset) not in off
            and not (offset == 0 and start_half == "second")
            and not (start + dt.timedelta(days=offset) == end and end_half == "first")
        ]
        if len(whole) >= 2:
            return request, employee, office, (whole[0], whole[1])
    pytest.fail("the seed has no approved request with two whole working days")
