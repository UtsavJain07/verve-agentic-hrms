"""The executor on the seeded company: the role, the read-only transaction, the time limit, the
settings check after each statement, the unpooled connection, and values as JSON.

Statements go straight to the executor (`run_raw`), as if the validator had let them through,
so each guard is seen on its own.
"""

import asyncio
import time
from collections.abc import Iterator
from typing import Final

import pytest

from testkit import LogCapture
from testkit.analytics import TODAY, analytics_sessions_on, owner_rows, run_raw
from testkit.databases import Database, Roles, copy_database, drop_database
from testkit.rls import persona_principals, user_context
from testkit.timing import budget
from verve.ai.analytics.execute import ExecutionError, ExecutionFailure
from verve.ai.analytics.validate import MAX_ROWS
from verve.core.context import RequestContext
from verve.core.security import Principal
from verve.modules.identity.schemas import Persona

LOCK_KEY: Final = 8080
TAMPERING: Final = [
    pytest.param("SELECT set_config('app.role', 'hr', true) AS r", id="role"),
    pytest.param(
        "SELECT set_config('app.employee_id', '00000000-0000-0000-0000-000000000000', true) AS e",
        id="employee",
    ),
    pytest.param("SELECT set_config('app.user_id', '', true) AS u", id="user"),
    pytest.param("SELECT set_config('app.today', '2030-01-01', true) AS t", id="today"),
    pytest.param("SELECT set_config('role', 'verve_app', true) AS r", id="current-user"),
]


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


@pytest.fixture
def arjun(people: dict[Persona, Principal]) -> RequestContext:
    return user_context(people[Persona.ARJUN])


async def test_the_statement_runs_as_the_analytics_role_read_only_within_three_seconds(
    seeded: Database, arjun: RequestContext
) -> None:
    async with analytics_sessions_on(seeded.app_url) as sessions:
        result = await run_raw(
            sessions,
            arjun,
            "SELECT current_user::text AS who, current_setting('transaction_read_only') AS ro, "
            "current_setting('statement_timeout') AS timeout, "
            "current_setting('app.today') AS today, current_setting('app.role') AS role",
        )

    assert result.rows == (("verve_analytics", "on", "3s", TODAY.isoformat(), "manager"),)


async def test_a_long_statement_is_cancelled_at_three_seconds_and_never_retried(
    seeded: Database, arjun: RequestContext
) -> None:
    started = time.perf_counter()
    async with analytics_sessions_on(seeded.app_url) as sessions:
        with pytest.raises(ExecutionError) as raised:
            await run_raw(sessions, arjun, "SELECT pg_sleep(5) AS slept")

    assert raised.value.kind is ExecutionFailure.TIMED_OUT
    assert time.perf_counter() - started < budget(4.5)


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM analytics.employees_dim",
        "UPDATE analytics.leave_daily SET amount = 0",
        "INSERT INTO analytics.hiring_funnel (stage) VALUES ('x')",
    ],
)
async def test_a_write_through_a_view_fails_and_changes_nothing(
    seeded: Database, people: dict[Persona, Principal], sql: str
) -> None:
    before = owner_rows(seeded.owner_url, "SELECT count(*) FROM app.employees")
    async with analytics_sessions_on(seeded.app_url) as sessions:
        with pytest.raises(ExecutionError):
            await run_raw(sessions, user_context(people[Persona.MEERA]), sql)

    assert owner_rows(seeded.owner_url, "SELECT count(*) FROM app.employees") == before


@pytest.mark.parametrize("sql", TAMPERING)
async def test_a_statement_that_changes_its_scope_is_discarded_and_logged(
    seeded: Database, arjun: RequestContext, logs: LogCapture, sql: str
) -> None:
    async with analytics_sessions_on(seeded.app_url) as sessions:
        with pytest.raises(ExecutionError) as raised:
            await run_raw(sessions, arjun, sql)

    assert raised.value.kind is ExecutionFailure.SCOPE_TAMPERED
    assert len(logs.events("analytics.scope_tampered")) == 1


async def test_a_table_outside_the_views_is_denied_and_logged(
    seeded: Database, arjun: RequestContext, logs: LogCapture
) -> None:
    async with analytics_sessions_on(seeded.app_url) as sessions:
        with pytest.raises(ExecutionError) as raised:
            await run_raw(sessions, arjun, "SELECT count(*) FROM app.employees")

    assert raised.value.kind is ExecutionFailure.DENIED
    assert len(logs.events("analytics.denied")) == 1


async def test_two_statements_in_one_text_are_refused(
    seeded: Database, arjun: RequestContext
) -> None:
    async with analytics_sessions_on(seeded.app_url) as sessions:
        with pytest.raises(ExecutionError) as raised:
            await run_raw(sessions, arjun, "SELECT 1 AS a; SELECT 2 AS b")

    assert raised.value.kind is ExecutionFailure.SQL_ERROR


async def test_each_statement_gets_a_connection_of_its_own(
    seeded: Database, arjun: RequestContext
) -> None:
    async with analytics_sessions_on(seeded.app_url) as sessions:
        first = await run_raw(sessions, arjun, "SELECT pg_backend_pid() AS pid")
        second = await run_raw(sessions, arjun, "SELECT pg_backend_pid() AS pid")

    assert first.rows != second.rows


async def test_an_advisory_lock_does_not_outlive_its_statement(
    seeded: Database, arjun: RequestContext
) -> None:
    held = (
        "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND objid = %(key)s "
        "AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
    )
    async with analytics_sessions_on(seeded.app_url) as sessions:
        result = await run_raw(sessions, arjun, f"SELECT pg_advisory_lock({LOCK_KEY}) AS locked")

    assert result.row_count == 1
    deadline = time.perf_counter() + budget(5.0)
    while owner_rows(seeded.owner_url, held, {"key": LOCK_KEY}) != [(0,)]:
        assert time.perf_counter() < deadline, "the advisory lock is still held"
        await asyncio.sleep(0.05)


async def test_values_come_back_as_json(seeded: Database, arjun: RequestContext) -> None:
    async with analytics_sessions_on(seeded.app_url) as sessions:
        result = await run_raw(
            sessions,
            arjun,
            "SELECT 1.234567891::numeric AS ratio, 1234567.891::numeric AS amount, "
            "12.5::numeric AS half, 3::bigint AS whole, DATE '2026-10-01' AS month, "
            "true AS flag, NULL::text AS nothing, 'Engineering' AS label",
        )

    assert result.rows == ((1.23457, 1234567.89, 12.5, 3, "2026-10-01", True, None, "Engineering"),)
    assert [(column.name, column.kind.value) for column in result.columns] == [
        ("ratio", "number"),
        ("amount", "number"),
        ("half", "number"),
        ("whole", "number"),
        ("month", "date"),
        ("flag", "boolean"),
        ("nothing", "text"),
        ("label", "text"),
    ]


async def test_at_most_a_thousand_rows_come_back(seeded: Database, arjun: RequestContext) -> None:
    async with analytics_sessions_on(seeded.app_url) as sessions:
        result = await run_raw(sessions, arjun, "SELECT n FROM generate_series(1, 1500) AS n")

    assert result.row_count == MAX_ROWS


async def test_without_a_context_the_views_hold_no_row(seeded: Database) -> None:
    async with analytics_sessions_on(seeded.app_url) as sessions:
        result = await run_raw(sessions, None, "SELECT count(*) AS n FROM analytics.employees_dim")

    assert result.rows == ((0,),)
