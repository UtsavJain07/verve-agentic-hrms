"""Running a validated statement read-only, under the asker's scope, on its own connection.

`run_validated` opens a transaction on the unpooled analytics engine for the asker's context
(its `after_begin` hook sets `app.user_id`, `app.employee_id`, `app.role`, `app.break_glass` and
the statement timeout), then, in order: makes it read-only, sets a 3 second statement timeout and
`app.today`, switches to `verve_analytics` (which may read the analytics views and nothing else),
runs the statement (up to 1,000 rows), and checks, still in the transaction, that the role and
the settings the views read are unchanged. A changed one discards the result: a statement that
slipped past the validator cannot widen its own scope. The transaction always rolls back, and
the connection is closed after it, so no lock or setting outlives the statement.

The statement goes to the server with the extended protocol (results in binary), which runs
exactly one statement: even text that never passed the validator cannot end the read-only
transaction and start another.
Values come back as JSON: numbers (a decimal keeps 6 significant digits, and at least its cents),
ISO dates, text and booleans, `None` for NULL.
"""

import datetime as dt
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from typing import Any, Final

import psycopg
import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verve.ai.analytics.charts import ColumnKind, ResultCell, ResultColumn
from verve.ai.analytics.validate import MAX_ROWS, ValidatedSql
from verve.core.context import RequestContext
from verve.core.rls import CONTEXT_KEY, context_settings

log = structlog.get_logger(__name__)

ANALYTICS_ROLE: Final = "verve_analytics"
STATEMENT_TIMEOUT: Final = "3s"
SIGNIFICANT_DIGITS: Final = 6
MIN_DECIMALS: Final = 2
# SQLSTATEs: the statement timed out; a privilege was refused; classes the model can correct
# (syntax and access rules, data exceptions).
QUERY_CANCELED: Final = "57014"
INSUFFICIENT_PRIVILEGE: Final = "42501"
CORRECTABLE_CLASSES: Final = frozenset({"42", "22"})
# Each statement of the preamble runs on its own, before the asker's.
PREAMBLE: Final = (
    "SET TRANSACTION READ ONLY",
    f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT}'",
)
SET_TODAY: Final = "SELECT set_config('app.today', %s, true)"
SET_ROLE: Final = f"SET LOCAL ROLE {ANALYTICS_ROLE}"
SETTINGS: Final = (
    "SELECT current_user::text, current_setting('app.role', true), "
    "current_setting('app.employee_id', true), current_setting('app.user_id', true), "
    "current_setting('app.today', true)"
)
# Postgres type OIDs the views' columns use, by the kind of value they hold.
TYPE_KINDS: Final[Mapping[int, ColumnKind]] = {
    16: ColumnKind.BOOLEAN,
    20: ColumnKind.NUMBER,
    21: ColumnKind.NUMBER,
    23: ColumnKind.NUMBER,
    700: ColumnKind.NUMBER,
    701: ColumnKind.NUMBER,
    1700: ColumnKind.NUMBER,
    1082: ColumnKind.DATE,
    1114: ColumnKind.DATE,
    1184: ColumnKind.DATE,
}


class ExecutionFailure(StrEnum):
    """Why a statement did not return rows."""

    TIMED_OUT = "timed_out"
    DENIED = "denied"
    SQL_ERROR = "sql_error"
    SCOPE_TAMPERED = "scope_tampered"
    FAILED = "failed"


class ExecutionError(Exception):
    """A statement failed; `kind` says how, `detail` is the text self-correction may read."""

    def __init__(self, kind: ExecutionFailure, detail: str) -> None:
        """Record how the statement failed."""
        super().__init__(detail)
        self.kind = kind
        self.detail = detail


@dataclass(frozen=True, slots=True)
class ResultSet:
    """The rows a statement returned.

    Attributes:
        columns: The columns, with their kinds.
        rows: The rows, as JSON-ready values.
        row_count: How many rows.
        elapsed_ms: How long the statement took.
    """

    columns: tuple[ResultColumn, ...]
    rows: tuple[tuple[ResultCell, ...], ...]
    row_count: int
    elapsed_ms: int


async def run_validated(
    sessions: async_sessionmaker[AsyncSession],
    context: RequestContext | None,
    validated: ValidatedSql,
    *,
    today: dt.date,
) -> ResultSet:
    """Run one validated statement for `context`.

    Args:
        sessions: The analytics session factory (unpooled).
        context: Who the statement runs for; `None` sees no row.
        validated: The statement.
        today: The business date the views read as `app.today`.

    Returns:
        The rows.

    Raises:
        ExecutionError: If the statement timed out, was denied, had an SQL error, changed the
            session's scope or failed otherwise.
    """
    async with sessions() as session:
        session.info[CONTEXT_KEY] = context
        try:
            # Opening the session's transaction sets the context (the `after_begin` hook).
            connection = await (await session.connection()).get_raw_connection()
            driver = connection.driver_connection
            if not isinstance(driver, psycopg.AsyncConnection):
                raise ExecutionError(
                    ExecutionFailure.FAILED, "The analytics engine is not psycopg."
                )
            return await _run(driver, context, validated, today)
        finally:
            await session.rollback()


async def _run(
    driver: psycopg.AsyncConnection[Any],
    context: RequestContext | None,
    validated: ValidatedSql,
    today: dt.date,
) -> ResultSet:
    async with driver.cursor() as cursor:
        try:
            for statement in PREAMBLE:
                await cursor.execute(statement)
            await cursor.execute(SET_TODAY, (today.isoformat(),))
            await cursor.execute(SET_ROLE)
            started = time.perf_counter()
            # Binary results make psycopg send the text with the extended protocol, which runs
            # one statement only (with no parameters it would use the simple protocol).
            await cursor.execute(_literal(validated.sql), (), binary=True)
            columns = _columns(cursor.description)
            fetched = await cursor.fetchmany(MAX_ROWS) if cursor.description else []
            elapsed_ms = round((time.perf_counter() - started) * 1000)
            await cursor.execute(SETTINGS)
            settings = await cursor.fetchone()
        except psycopg.Error as error:
            raise _failure(error, context) from error
    _check_settings(settings, context, today)
    rows = tuple(tuple(json_value(value) for value in row) for row in fetched)
    return ResultSet(columns=columns, rows=rows, row_count=len(rows), elapsed_ms=elapsed_ms)


def json_value(value: object) -> ResultCell:
    """Return a value of a result as JSON: a number, an ISO date, text, a boolean or `None`."""
    if value is None or isinstance(value, bool | int | str):
        return value
    if isinstance(value, Decimal):
        return _number(value)
    if isinstance(value, float):
        return _number(Decimal(repr(value)))
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    return str(value)


def _number(value: Decimal) -> int | float:
    if not value.is_finite():
        return float(value)
    if value == value.to_integral_value():
        return int(value)
    # 6 significant digits, but never fewer than 2 decimals: an amount keeps its cents.
    decimals = max(MIN_DECIMALS, SIGNIFICANT_DIGITS - value.adjusted() - 1)
    return float(round(value, decimals))


def _literal(sql: str) -> str:
    """Return the statement with `%` doubled, since it is sent with (empty) parameters."""
    return sql.replace("%", "%%")


def _columns(description: Sequence[Any] | None) -> tuple[ResultColumn, ...]:
    if not description:
        return ()
    return tuple(
        ResultColumn(name=column.name, kind=TYPE_KINDS.get(column.type_code, ColumnKind.TEXT))
        for column in description
    )


def _check_settings(
    settings: tuple[Any, ...] | None, context: RequestContext | None, today: dt.date
) -> None:
    """Raise unless the role and every setting the views read are as they were set."""
    expected = context_settings(context)
    wanted = (
        ANALYTICS_ROLE,
        expected["role"],
        expected["employee_id"],
        expected["user_id"],
        today.isoformat(),
    )
    found = tuple("" if value is None else str(value) for value in settings or ())
    if found != wanted:
        log.warning(
            "analytics.scope_tampered",
            user_id=expected["user_id"],
            role=expected["role"],
        )
        raise ExecutionError(
            ExecutionFailure.SCOPE_TAMPERED,
            "The statement changed the session's settings, so its result was discarded.",
        )


def _failure(error: psycopg.Error, context: RequestContext | None) -> ExecutionError:
    """Map a database error to how the statement failed."""
    state = error.sqlstate or ""
    detail = _first_line(error)
    if state == QUERY_CANCELED:
        return ExecutionError(ExecutionFailure.TIMED_OUT, "The statement ran longer than 3 s.")
    if state == INSUFFICIENT_PRIVILEGE:
        settings = context_settings(context)
        log.warning(
            "analytics.denied", user_id=settings["user_id"], role=settings["role"], detail=detail
        )
        return ExecutionError(ExecutionFailure.DENIED, detail)
    if state[:2] in CORRECTABLE_CLASSES:
        return ExecutionError(ExecutionFailure.SQL_ERROR, detail)
    return ExecutionError(ExecutionFailure.FAILED, detail)


def _first_line(error: psycopg.Error) -> str:
    text = (error.diag.message_primary or str(error)).strip()
    return text.splitlines()[0] if text else type(error).__name__
