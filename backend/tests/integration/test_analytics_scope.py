"""The analytics views never return rows outside the asker's scope.

Every view is read through the executor (as `verve_analytics`, bypassing the validator) for each
context: Priya (an employee), an employee in Pune outside Arjun's reporting line, Arjun (a
manager), Meera (HR), Kabir (an admin), the system and no context at all. What each sees must
equal an oracle the schema owner computes from the base tables: the view's own query with every
base table cut down, by hand, to the rows the scope rule gives that context. Row level security
plays no part in the oracle (the owner bypasses it), so a policy that let one row too many through
would show as a different count or digest.

Generated statements the validator accepts (projections, filters, aggregates, joins on declared
keys) run as Arjun too, and return what the same statement returns over the oracle's views.
"""

import asyncio
import importlib.util
import re
import uuid
from collections import Counter
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import psycopg
import pytest
from hypothesis import HealthCheck, given, settings

from testkit.analytics import (
    BASE_TABLES,
    TODAY,
    VIEWS,
    analytics_queries,
    analytics_sessions_on,
    employee_context,
    owner_rows,
    run_raw,
    subtree,
)
from testkit.databases import Database, Roles, copy_database, drop_database
from testkit.rls import persona_principals, user_context
from verve.ai.analytics.catalogue import Catalogue
from verve.ai.analytics.execute import (
    ExecutionError,
    ExecutionFailure,
    ResultSet,
    json_value,
    run_validated,
)
from verve.ai.analytics.validate import ValidatedSql, validate_sql
from verve.core.context import RequestContext, system_context
from verve.core.db import libpq_url
from verve.core.security import Role
from verve.modules.identity.schemas import Persona

VIEWS_MIGRATION: Final = (
    Path(__file__).resolve().parents[2] / "migrations" / "versions" / "0034_analytics_views.py"
)
WHO: Final = ("nobody", "system", "priya", "pune", "arjun", "meera", "kabir")
PEOPLE_VIEWS: Final = ("employees_dim", "attendance_daily", "leave_daily")
DIGEST: Final = (
    "SELECT count(*)::integer, md5(coalesce(string_agg(v::text, '|' ORDER BY v::text), '')) "
    "FROM {source} v"
)
# A base table, not a setting such as 'app.today'.
BASE_TABLE: Final = re.compile(r"(?<!')\bapp\.(\w+)\b")
VIEW_NAME: Final = re.compile(r"\banalytics\.(\w+)\b")
FINAL_LIMIT: Final = re.compile(r" LIMIT \d+$")
CATALOGUE: Final = Catalogue.load()


@dataclass(frozen=True, slots=True)
class Scope:
    """What one context may see, by the scope rule.

    Attributes:
        context: The context, or `None` for none.
        role: The database role it sets (empty without a context).
        me: Its employee record, if any.
        people: The employee records in its scope.
    """

    context: RequestContext | None
    role: str
    me: uuid.UUID | None
    people: frozenset[uuid.UUID]


@dataclass(frozen=True, slots=True)
class Company:
    """The module's copy of the seeded company, with each context's scope.

    Attributes:
        database: The copy.
        scopes: Each context's scope, by who holds it.
        queries: Each view's query, by the view's name.
        everyone: Every employee record's id, as text.
    """

    database: Database
    scopes: Mapping[str, Scope]
    queries: Mapping[str, str]
    everyone: frozenset[str]


@pytest.fixture(scope="module")
def company(admin_url: str, roles: Roles, company_template: Database) -> Iterator[Company]:
    copy = copy_database(admin_url, roles, company_template.name)
    everyone = frozenset(
        str(row[0]) for row in owner_rows(copy.owner_url, "SELECT id FROM app.employees")
    )
    try:
        yield Company(copy, _scopes(copy.owner_url), _view_queries(), everyone)
    finally:
        drop_database(admin_url, copy.name)


@pytest.mark.parametrize("who", WHO)
@pytest.mark.parametrize("view", VIEWS)
async def test_each_view_returns_exactly_the_rows_of_the_askers_scope(
    company: Company, view: str, who: str
) -> None:
    scope = company.scopes[who]
    source = f"analytics.{view}"
    async with analytics_sessions_on(company.database.app_url) as sessions:
        seen = await run_raw(sessions, scope.context, DIGEST.format(source=source))

    expected = _oracle(company.database.owner_url, company.queries[view], scope)

    assert tuple(seen.rows[0]) == expected
    if who in {"nobody", "system"}:
        assert expected[0] == 0


@pytest.mark.parametrize("view", VIEWS)
async def test_hr_sees_rows_in_every_view(company: Company, view: str) -> None:
    async with analytics_sessions_on(company.database.app_url) as sessions:
        seen = await run_raw(
            sessions,
            company.scopes["meera"].context,
            f"SELECT count(*) FROM analytics.{view}",  # noqa: S608
        )

    count = seen.rows[0][0]
    assert isinstance(count, int)
    assert count > 0


@pytest.mark.parametrize("view", PEOPLE_VIEWS)
async def test_arjun_sees_their_subtree_and_themselves_and_no_one_else(
    company: Company, view: str
) -> None:
    arjun = company.scopes["arjun"]
    async with analytics_sessions_on(company.database.app_url) as sessions:
        seen = await run_raw(
            sessions,
            arjun.context,
            f"SELECT DISTINCT employee_id FROM analytics.{view}",  # noqa: S608
        )

    people = {uuid.UUID(str(row[0])) for row in seen.rows}
    assert people <= arjun.people
    if view == "employees_dim":
        assert people == arjun.people
        assert arjun.me in people
        assert len(people) > 1


async def test_arjun_sees_only_their_own_requisitions_in_the_funnel(company: Company) -> None:
    arjun = company.scopes["arjun"]
    own = {
        row[0]
        for row in owner_rows(
            company.database.owner_url,
            "SELECT id FROM app.requisitions WHERE hiring_manager_id = %(me)s",
            {"me": arjun.me},
        )
    }
    async with analytics_sessions_on(company.database.app_url) as sessions:
        seen = await run_raw(
            sessions, arjun.context, "SELECT DISTINCT requisition_id FROM analytics.hiring_funnel"
        )

    assert own
    assert {uuid.UUID(str(row[0])) for row in seen.rows} == own


@pytest.mark.parametrize("who", ["arjun", "kabir", "priya"])
async def test_only_hr_reads_payroll(company: Company, who: str) -> None:
    async with analytics_sessions_on(company.database.app_url) as sessions:
        seen = await run_raw(
            sessions, company.scopes[who].context, "SELECT count(*) FROM analytics.payroll_monthly"
        )

    assert seen.rows == ((0,),)


@pytest.mark.parametrize("who", ["arjun", "meera"])
async def test_the_analytics_role_reads_no_base_table(company: Company, who: str) -> None:
    tables = [
        row[0]
        for row in owner_rows(
            company.database.owner_url,
            "SELECT tablename::text FROM pg_tables WHERE schemaname = 'app' ORDER BY 1",
        )
    ]
    assert set(BASE_TABLES) <= set(tables)

    refused: list[str] = []
    async with analytics_sessions_on(company.database.app_url) as sessions:
        for table in tables:
            with pytest.raises(ExecutionError) as error:
                await run_raw(
                    sessions,
                    company.scopes[who].context,
                    f"SELECT 1 FROM app.{table} LIMIT 1",  # noqa: S608
                )
            if error.value.kind is ExecutionFailure.DENIED:
                refused.append(table)

    assert refused == tables


# Few examples: each copies no data but runs a statement twice, as Arjun and as the oracle.
@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(sql=analytics_queries(CATALOGUE, Role.MANAGER))
def test_whatever_arjun_may_ask_returns_only_what_their_scope_holds(
    company: Company, sql: str
) -> None:
    arjun = company.scopes["arjun"]
    validated = validate_sql(sql, CATALOGUE, role=Role.MANAGER)
    assert isinstance(validated, ValidatedSql), (sql, validated)

    seen = asyncio.run(_run_as(company.database.app_url, arjun.context, validated))
    expected = _oracle_rows(company, validated.sql, arjun)

    rows = Counter(seen.rows)
    # A LIMIT may cut the rows short, never add one.
    assert not rows - expected, validated.sql
    if seen.row_count < validated.limit:
        assert rows == expected, validated.sql
    people = {cell for row in seen.rows for cell in row if cell in company.everyone}
    assert people <= {str(person) for person in arjun.people}, validated.sql


async def _run_as(url: str, context: RequestContext | None, validated: ValidatedSql) -> ResultSet:
    async with analytics_sessions_on(url) as sessions:
        return await run_validated(sessions, context, validated, today=TODAY)


def _scopes(owner_url: str) -> dict[str, Scope]:
    people = persona_principals(owner_url)
    everyone = frozenset(row[0] for row in owner_rows(owner_url, "SELECT id FROM app.employees"))
    arjun = people[Persona.ARJUN]
    assert arjun.employee_id is not None
    team = frozenset(subtree(owner_url, arjun.employee_id))
    pune = _pune_employee(owner_url, team)
    scopes = {
        "nobody": Scope(None, "", None, frozenset()),
        "system": Scope(system_context("test"), "system", None, frozenset()),
        "pune": Scope(employee_context(pune), "employee", pune, frozenset({pune})),
        "arjun": Scope(user_context(arjun), "manager", arjun.employee_id, team),
    }
    for who, persona, role in (
        ("priya", Persona.PRIYA, "employee"),
        ("meera", Persona.MEERA, "hr"),
        ("kabir", Persona.KABIR, "admin"),
    ):
        principal = people[persona]
        assert principal.role == role
        assert principal.employee_id is not None
        seen = everyone if role in {"hr", "admin"} else frozenset({principal.employee_id})
        scopes[who] = Scope(user_context(principal), role, principal.employee_id, seen)
    return scopes


def _pune_employee(owner_url: str, team: frozenset[uuid.UUID]) -> uuid.UUID:
    """Return someone in the Pune office who manages no one and is outside Arjun's subtree."""
    rows = owner_rows(
        owner_url,
        "SELECT e.id FROM app.employees e JOIN app.locations l ON l.id = e.location_id "
        "WHERE l.city = 'Pune' AND e.exit_date IS NULL AND NOT e.id = ANY(%(team)s) "
        "AND NOT EXISTS (SELECT 1 FROM app.employees r WHERE r.manager_id = e.id) "
        "ORDER BY e.code LIMIT 1",
        {"team": list(team)},
    )
    assert rows, "the seed has no one in Pune outside Arjun's subtree"
    found: uuid.UUID = rows[0][0]
    return found


def _view_queries() -> dict[str, str]:
    """Return each view's query, as the migration creates it."""
    spec = importlib.util.spec_from_file_location("analytics_views_migration", VIEWS_MIGRATION)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    views: tuple[tuple[str, str], ...] = module.VIEWS
    return dict(views)


def _scoped_table(table: str) -> str:
    """Return the rows of a base table the scope rule lets a context see, as a subquery."""
    all_rows = "%(role)s IN ('hr', 'admin')"
    jobs = f"{all_rows} OR (%(role)s = 'manager' AND hiring_manager_id = %(me)s)"
    conditions = {
        "employees": "id = ANY(%(people)s)",
        "attendance": "employee_id = ANY(%(people)s)",
        "leave_requests": "employee_id = ANY(%(people)s)",
        "departments": "%(member)s",
        "locations": "%(member)s",
        "leave_types": "%(member)s",
        "holidays": "%(member)s",
        "payroll_runs": "%(role)s = 'hr'",
        "payslips": "%(role)s = 'hr'",
        "requisitions": jobs,
        "applications": f"requisition_id IN (SELECT id FROM app.requisitions WHERE {jobs})",  # noqa: S608
        "application_moves": (
            "application_id IN (SELECT id FROM app.applications WHERE requisition_id IN "  # noqa: S608
            f"(SELECT id FROM app.requisitions WHERE {jobs}))"
        ),
    }
    return f"(SELECT * FROM app.{table} WHERE {conditions[table]})"  # noqa: S608


def _scoped(query: str) -> str:
    """Return a view's query with every base table cut down to the rows of the scope rule."""
    return BASE_TABLE.sub(lambda found: _scoped_table(found.group(1)), query)


def _parameters(scope: Scope) -> dict[str, Any]:
    """Return the values the scoped base tables read for `scope`."""
    return {
        "role": scope.role,
        "me": scope.me,
        "people": list(scope.people),
        "member": scope.role in {"hr", "admin", "manager", "employee"},
    }


def _oracle(owner_url: str, query: str, scope: Scope) -> tuple[Any, ...]:
    """Return the row count and digest of the view's query over the scoped base tables."""
    statement = DIGEST.format(source=f"({_scoped(query)})")
    with psycopg.connect(libpq_url(owner_url)) as conn:
        conn.execute("SELECT set_config('app.today', %s, true)", (TODAY.isoformat(),))
        row = conn.execute(statement, _parameters(scope)).fetchone()
    assert row is not None
    return tuple(row)


def _oracle_rows(company: Company, sql: str, scope: Scope) -> Counter[tuple[Any, ...]]:
    """Return every row of a validated statement over the oracle's views, without its LIMIT.

    Each view becomes its query over the scoped base tables; `%` is doubled first, since the
    scope rule's values are sent as parameters.
    """
    unlimited = FINAL_LIMIT.sub("", sql.replace("%", "%%"))
    statement = VIEW_NAME.sub(
        lambda found: f"({_scoped(company.queries[found.group(1)])})", unlimited
    )
    with psycopg.connect(libpq_url(company.database.owner_url)) as conn:
        conn.execute("SELECT set_config('app.today', %s, true)", (TODAY.isoformat(),))
        rows = conn.execute(statement, _parameters(scope)).fetchall()
    return Counter(tuple(json_value(value) for value in row) for row in rows)
