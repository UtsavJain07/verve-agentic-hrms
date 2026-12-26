"""Helpers for the tests of Ask your data: the catalogue, the validator and the views."""

import json
import random
import uuid
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from datetime import date
from typing import Any, Final

import psycopg
from hypothesis import strategies as st
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from testkit.databases import fetch_all
from verve.ai.analytics.answer import AnalyticsDeps
from verve.ai.analytics.catalogue import Catalogue, CatalogueColumn, CatalogueView
from verve.ai.analytics.charts import ColumnKind
from verve.ai.analytics.execute import ResultSet, run_validated
from verve.ai.analytics.validate import MAX_ROWS, ValidatedSql
from verve.ai.llm import Gateway
from verve.core.clock import FrozenClock
from verve.core.config import ANALYTICS_STATEMENT_TIMEOUT_MS
from verve.core.context import Channel, RequestContext
from verve.core.db import libpq_url, make_engine, make_session_factory
from verve.core.ids import IdFactory
from verve.core.security import Principal, Role

# The seeded company's today: the frozen clock's anchor.
TODAY: Final = date(2026, 10, 26)
VIEWS: Final = (
    "employees_dim",
    "headcount_monthly",
    "attrition_monthly",
    "attendance_daily",
    "leave_daily",
    "payroll_monthly",
    "hiring_funnel",
)
# The thirteen base tables the views read.
BASE_TABLES: Final = (
    "reporting_closure",
    "employees",
    "departments",
    "locations",
    "leave_types",
    "holidays",
    "attendance",
    "leave_requests",
    "payroll_runs",
    "payslips",
    "requisitions",
    "applications",
    "application_moves",
)


@asynccontextmanager
async def analytics_sessions_on(url: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Yield the analytics session factory on `url`, unpooled as the app's is."""
    clock = FrozenClock(TODAY)
    engine = make_engine(url, pooled=False)
    try:
        yield make_session_factory(
            engine,
            clock=clock,
            ids=IdFactory(clock, random.Random(0), "test"),
            statement_timeout_ms=ANALYTICS_STATEMENT_TIMEOUT_MS,
        )
    finally:
        await engine.dispose()


@asynccontextmanager
async def analytics_deps_on(url: str, gateway: Gateway) -> AsyncIterator[AnalyticsDeps]:
    """Yield what answering a question needs on `url`: both session factories, on today.

    The clock is frozen, so the ids are random rather than seeded: questions logged by
    different calls on one database must not share an id.
    """
    clock = FrozenClock(TODAY)
    engine = make_engine(url)
    try:
        async with analytics_sessions_on(url) as analytics:
            yield AnalyticsDeps(
                sessions=make_session_factory(
                    engine, clock=clock, ids=IdFactory(clock, None, "test")
                ),
                analytics_sessions=analytics,
                gateway=gateway,
                clock=clock,
                catalogue=Catalogue.load(),
            )
    finally:
        await engine.dispose()


def sql_draft(sql: str, chart: Mapping[str, Any] | None = None, explanation: str = "") -> str:
    """Return a scripted answer of the SQL prompt: the statement, a chart and an explanation."""
    drawn = chart or {"type": "table", "title": "Answer", "y": ["n"]}
    return json.dumps({"sql": sql, "chart": drawn, "explanation": explanation or "A test."})


def unchecked(sql: str) -> ValidatedSql:
    """Wrap a statement as if the validator had accepted it, to send it straight to the executor."""
    return ValidatedSql(sql=sql, views=(), columns=(), limit=MAX_ROWS, clamped=False)


async def run_raw(
    sessions: async_sessionmaker[AsyncSession],
    context: RequestContext | None,
    sql: str,
    *,
    today: date = TODAY,
) -> ResultSet:
    """Run `sql` through the executor for `context`, bypassing the validator."""
    return await run_validated(sessions, context, unchecked(sql), today=today)


def employee_context(employee_id: uuid.UUID, role: Role = Role.EMPLOYEE) -> RequestContext:
    """Return the context of someone with the employee record `employee_id`.

    The views read only the role and the employee record, so the user id is made up.
    """
    principal = Principal(uuid.uuid5(uuid.NAMESPACE_URL, str(employee_id)), employee_id, role)
    return RequestContext(principal=principal, channel=Channel.UI)


def owner_rows(
    owner_url: str, query: str, params: Mapping[str, Any] | None = None
) -> list[tuple[Any, ...]]:
    """Run one query as the schema owner, which row-level security does not limit."""
    with psycopg.connect(libpq_url(owner_url)) as conn:
        return conn.execute(query, params).fetchall()


def subtree(owner_url: str, manager: uuid.UUID) -> set[uuid.UUID]:
    """Return the employee records in `manager`'s reporting subtree, the manager included."""
    rows = fetch_all(
        owner_url,
        "SELECT descendant_id FROM app.reporting_closure WHERE ancestor_id = %s",
        (manager,),
    )
    return {manager} | {row[0] for row in rows}


def live_columns(owner_url: str) -> dict[str, dict[str, str]]:
    """Return each view of the `analytics` schema with its columns' types, read as the owner."""
    rows = fetch_all(
        owner_url,
        "SELECT table_name::text, column_name::text, data_type::text "
        "FROM information_schema.columns WHERE table_schema = 'analytics' "
        "ORDER BY table_name, ordinal_position",
    )
    live: dict[str, dict[str, str]] = {}
    for view, column, data_type in rows:
        live.setdefault(view, {})[column] = data_type
    return live


# Generated queries: what the catalogue lets a role ask, in the shapes the model writes.

# Views with a row per person and day; two of them join on the person only, so that no join
# outgrows the executor's timeout.
MANY_ROWS: Final = frozenset({"attendance_daily", "leave_daily"})
TEXT_VALUES: Final = (
    "Engineering",
    "Finance",
    "Pune",
    "Bengaluru",
    "active",
    "present",
    "absent",
    "CL",
    "EMP-0042",
    "applied",
)
PATTERNS: Final = ("E%", "%a%", "P%", "%-00%")
FIRST_DAY: Final = date(2024, 1, 1)
LAST_DAY: Final = date(2026, 12, 31)
OUTPUT_KINDS: Final = (ColumnKind.TEXT, ColumnKind.DATE, ColumnKind.BOOLEAN)
SourceColumn = tuple[str, CatalogueColumn]


def analytics_queries(catalogue: Catalogue, role: Role) -> st.SearchStrategy[str]:
    """Return statements over the views `role` may use that the validator should accept.

    Each reads one view, or two joined on a key both declare; projects columns (perhaps
    `DISTINCT`) or groups by up to two columns with counts, sums, minimums and maximums; filters
    on up to three conditions of each column's kind; and perhaps ends with a `LIMIT`.
    """
    return _queries(catalogue.views_for(role))


@st.composite
def _queries(draw: st.DrawFn, views: Sequence[CatalogueView]) -> str:
    first = draw(st.sampled_from(views))
    partners = [
        (view, key)
        for view in views
        if view.name != first.name
        for key in first.join_keys
        if key in view.join_keys and _joinable(first, view, key)
    ]
    sources: tuple[tuple[str, CatalogueView], ...]
    joined = draw(st.booleans()) if partners else False
    if joined:
        second, key = draw(st.sampled_from(partners))
        sources = (("a", first), ("b", second))
        relations = f"analytics.{first.name} a JOIN analytics.{second.name} b ON a.{key} = b.{key}"
        head, tail = draw(_aggregates(sources))
    else:
        sources = (("a", first),)
        relations = f"analytics.{first.name} a"
        head, tail = draw(st.one_of(_projection(first), _aggregates(sources)))
    where = draw(_where(sources))
    limit = draw(st.none() | st.integers(1, MAX_ROWS))
    ending = "" if limit is None else f" LIMIT {limit}"
    return f"SELECT {head} FROM {relations}{where}{tail}{ending}"  # noqa: S608 - a test query


def _joinable(first: CatalogueView, second: CatalogueView, key: str) -> bool:
    return key == "employee_id" or not {first.name, second.name} <= MANY_ROWS


def _is_id(column: CatalogueColumn) -> bool:
    return column.name.endswith("_id")


@st.composite
def _projection(draw: st.DrawFn, view: CatalogueView) -> tuple[str, str]:
    names = draw(
        st.lists(
            st.sampled_from([column.name for column in view.columns]),
            min_size=1,
            max_size=4,
            unique=True,
        )
    )
    distinct = "DISTINCT " if draw(st.booleans()) else ""
    ordered = f" ORDER BY a.{names[0]}" if draw(st.booleans()) else ""
    return distinct + ", ".join(f"a.{name}" for name in names), ordered


@st.composite
def _aggregates(draw: st.DrawFn, sources: Sequence[tuple[str, CatalogueView]]) -> tuple[str, str]:
    columns = [(alias, column) for alias, view in sources for column in view.columns]
    groups = [
        (alias, column)
        for alias, column in columns
        if column.type in OUTPUT_KINDS and not _is_id(column)
    ]
    grouped = draw(
        st.lists(
            st.sampled_from(groups),
            max_size=2,
            unique_by=lambda pair: (pair[0], pair[1].name),
        )
    )
    measures = draw(st.lists(_measure(columns), min_size=1, max_size=3))
    keys = [f"{alias}.{column.name}" for alias, column in grouped]
    outputs = [f"{key} AS g{number}" for number, key in enumerate(keys)]
    outputs += [f"{measure} AS m{number}" for number, measure in enumerate(measures)]
    tail = f" GROUP BY {', '.join(keys)}" if keys else ""
    return ", ".join(outputs), tail


def _measure(columns: Sequence[SourceColumn]) -> st.SearchStrategy[str]:
    every = [f"{alias}.{column.name}" for alias, column in columns]
    numbers = [
        f"{alias}.{column.name}" for alias, column in columns if column.type is ColumnKind.NUMBER
    ]
    ordered = [
        f"{alias}.{column.name}"
        for alias, column in columns
        if column.type is not ColumnKind.BOOLEAN and not _is_id(column)
    ]
    options = [
        st.just("count(*)"),
        st.sampled_from(every).map(lambda ref: f"count(DISTINCT {ref})"),
        st.tuples(st.sampled_from(("min", "max")), st.sampled_from(ordered)).map(
            lambda pair: f"{pair[0]}({pair[1]})"
        ),
    ]
    if numbers:
        options.append(st.sampled_from(numbers).map(lambda ref: f"sum({ref})"))
    return st.one_of(options)


@st.composite
def _where(draw: st.DrawFn, sources: Sequence[tuple[str, CatalogueView]]) -> str:
    columns = [(alias, column) for alias, view in sources for column in view.columns]
    conditions = st.sampled_from(columns).flatmap(lambda pair: _condition(*pair))
    found = draw(st.lists(conditions, max_size=3))
    if not found:
        return ""
    joiner = draw(st.sampled_from((" AND ", " OR ")))
    return " WHERE " + joiner.join(f"({condition})" for condition in found)


def _condition(alias: str, column: CatalogueColumn) -> st.SearchStrategy[str]:
    ref = f"{alias}.{column.name}"
    if _is_id(column):
        ids = st.uuids().map(lambda value: f"'{value}'")
        return st.one_of(
            st.just(f"{ref} IS NOT NULL"),
            ids.map(lambda value: f"{ref} = {value}"),
            ids.map(lambda value: f"{ref} <> {value}"),
        )
    if column.type is ColumnKind.NUMBER:
        numbers = st.integers(0, 500)
        return st.one_of(
            numbers.map(lambda number: f"{ref} > {number}"),
            numbers.map(lambda number: f"{ref} <= {number}"),
            st.just(f"{ref} IS NOT NULL"),
        )
    if column.type is ColumnKind.DATE:
        days = st.dates(FIRST_DAY, LAST_DAY).map(lambda day: f"DATE '{day.isoformat()}'")
        return st.one_of(
            days.map(lambda day: f"{ref} >= {day}"),
            days.map(lambda day: f"{ref} < {day}"),
            st.tuples(days, days).map(lambda pair: f"{ref} BETWEEN {pair[0]} AND {pair[1]}"),
            st.just(f"{ref} IS NULL"),
        )
    if column.type is ColumnKind.BOOLEAN:
        return st.sampled_from((ref, f"NOT {ref}", f"{ref} IS NOT NULL"))
    words = st.sampled_from(TEXT_VALUES).map(lambda word: f"'{word}'")
    return st.one_of(
        words.map(lambda word: f"{ref} = {word}"),
        words.map(lambda word: f"{ref} <> {word}"),
        st.lists(words, min_size=1, max_size=3).map(lambda found: f"{ref} IN ({', '.join(found)})"),
        st.sampled_from(PATTERNS).map(lambda pattern: f"{ref} LIKE '{pattern}'"),
        st.just(f"{ref} IS NOT NULL"),
    )
