"""Database access: async SQLAlchemy engines and sessions over psycopg.

Hosting providers hand out URLs as `postgresql://` or `postgres://`. SQLAlchemy needs the driver
in the scheme (`postgresql+psycopg://`), while psycopg itself wants the plain libpq form, so
both conversions live here.

Every session carries the app's clock and id factory, and every transaction it begins carries a
`RequestContext` that row-level security reads (see `core/rls.py`). Routes get a session for the
signed-in user with `SessionDep`; code that needs another context, such as the sign-in
endpoints, opens one with `transaction(sessions, context)`.

Questions asked of the analytics views run on a second factory (`AnalyticsSessionsDep`) whose
engine keeps no pool: each query gets a new connection, closed afterwards, so nothing a query
sets or locks for its session can outlive it.

Model-backed requests (the assistant, policy answers, Ask your data) take their connections from
a third, smaller pool (`make_ai_engine`, `AiSessionsDep`), so a burst of them cannot starve the
rest of the API of connections.
"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Any, Final, cast

from fastapi import Depends, Request
from sqlalchemy import CursorResult, Result, event
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from verve.core.clock import Clock
from verve.core.config import (
    POSTGRES_URL_SCHEMES,
    STATEMENT_TIMEOUT_MS,
    BulkheadSettings,
    url_scheme,
)
from verve.core.context import ContextDep, RequestContext
from verve.core.errors import ServiceUnavailable
from verve.core.ids import IdFactory
from verve.core.models import stamp_entities
from verve.core.rls import CONTEXT_KEY, STATEMENT_TIMEOUT_KEY, apply_context

POOL_SIZE: Final = 5
MAX_OVERFLOW: Final = 5
POOL_TIMEOUT_SECONDS: Final = 10
CONNECT_TIMEOUT_SECONDS: Final = 5
# The session info key of an injected wait before each transaction (`INFRA_FAULTS`).
DB_LATENCY_KEY: Final = "db_latency_ms"
MILLIS_PER_SECOND: Final = 1000


def sqlalchemy_url(url: str) -> str:
    """Return `url` in the form SQLAlchemy needs, `postgresql+psycopg://...`."""
    return _with_scheme(url, "postgresql+psycopg")


def libpq_url(url: str) -> str:
    """Return `url` in the form psycopg and libpq accept, `postgresql://...`."""
    return _with_scheme(url, "postgresql")


def url_with_credentials(url: str, username: str, password: str) -> str:
    """Return `url` with its user name and password replaced, to connect as another role."""
    replaced = make_url(url).set(username=username, password=password)
    return replaced.render_as_string(hide_password=False)


class AppSession(Session):
    """The application's ORM session.

    Every transaction starts by setting its row-level security context, and every flush stamps
    ids and timestamps on entities.
    """


event.listen(AppSession, "after_begin", apply_context)
event.listen(AppSession, "before_flush", stamp_entities)


def make_engine(url: str, *, pooled: bool = True) -> AsyncEngine:
    """Create an engine with a small, pre-pinged pool, or with no pool at all.

    The engine connects on first use, so the API starts even while the database is down.

    Args:
        url: A PostgreSQL URL in any of the accepted forms.
        pooled: Whether connections are kept for reuse. Without a pool every checkout opens a
            new connection and every return closes it, so no session-level setting or lock is
            ever handed on to the next user.

    Returns:
        The engine.
    """
    connect_args = {"connect_timeout": CONNECT_TIMEOUT_SECONDS}
    if not pooled:
        return create_async_engine(
            sqlalchemy_url(url), poolclass=NullPool, connect_args=connect_args
        )
    return create_async_engine(
        sqlalchemy_url(url),
        pool_pre_ping=True,
        pool_size=POOL_SIZE,
        max_overflow=MAX_OVERFLOW,
        pool_timeout=POOL_TIMEOUT_SECONDS,
        connect_args=connect_args,
    )


def make_ai_engine(url: str, settings: BulkheadSettings) -> AsyncEngine:
    """Create the engine of the model-backed requests: its own small, pre-pinged pool.

    A request that finds every connection taken waits `AI_QUEUE_WAIT_SECONDS`, then fails, so
    the AI requests queue on their own pool instead of the main one.

    Args:
        url: A PostgreSQL URL in any of the accepted forms (the app role's, as the main pool's).
        settings: The pool's size, overflow and wait (`AI_DB_POOL_SIZE`, `AI_DB_MAX_OVERFLOW`,
            `AI_QUEUE_WAIT_SECONDS`).

    Returns:
        The engine; like the main one, it connects on first use.
    """
    return create_async_engine(
        sqlalchemy_url(url),
        pool_pre_ping=True,
        pool_size=settings.ai_db_pool_size,
        max_overflow=settings.ai_db_max_overflow,
        pool_timeout=settings.ai_queue_wait_seconds,
        connect_args={"connect_timeout": CONNECT_TIMEOUT_SECONDS},
    )


def make_session_factory(
    engine: AsyncEngine,
    *,
    clock: Clock,
    ids: IdFactory,
    statement_timeout_ms: int = STATEMENT_TIMEOUT_MS,
    db_latency_ms: int = 0,
) -> async_sessionmaker[AsyncSession]:
    """Create the factory of `AppSession`s that carry the app's clock and id factory.

    Args:
        engine: The engine the sessions use.
        clock: The clock that stamps rows.
        ids: The id factory that keys rows.
        statement_timeout_ms: The statement timeout each transaction sets.
        db_latency_ms: An injected wait before each transaction `transaction` opens, in
            milliseconds (`INFRA_FAULTS` `db:latency`, dev and test only); 0 for none.

    Returns:
        The session factory.
    """
    info: dict[str, object] = {
        "clock": clock,
        "ids": ids,
        STATEMENT_TIMEOUT_KEY: statement_timeout_ms,
    }
    if db_latency_ms:
        # Only with the fault: sessions without one carry nothing new.
        info[DB_LATENCY_KEY] = db_latency_ms
    return async_sessionmaker(
        engine, sync_session_class=AppSession, expire_on_commit=False, info=info
    )


@asynccontextmanager
async def transaction(
    sessions: async_sessionmaker[AsyncSession], context: RequestContext | None
) -> AsyncIterator[AsyncSession]:
    """Open a session and a transaction that acts for `context`.

    The transaction commits when the block ends normally and rolls back when it raises.

    Args:
        sessions: The session factory.
        context: Who the transaction acts for; `None` sees no protected row.

    Yields:
        The session.
    """
    async with sessions() as session:
        if latency_ms := session.info.get(DB_LATENCY_KEY, 0):  # injected fault: dev and test
            await asyncio.sleep(latency_ms / MILLIS_PER_SECOND)
        session.info[CONTEXT_KEY] = context
        async with session.begin():
            yield session


def session_clock(session: AsyncSession) -> Clock:
    """Return the clock the session stamps rows with."""
    clock: Clock = session.info["clock"]
    return clock


def session_ids(session: AsyncSession) -> IdFactory:
    """Return the id factory the session keys rows with."""
    ids: IdFactory = session.info["ids"]
    return ids


def rows_changed(result: Result[Any]) -> int:
    """Return how many rows an INSERT, UPDATE or DELETE changed."""
    # A statement that changes data returns a cursor result, which counts its rows.
    return cast("CursorResult[Any]", result).rowcount


def violated_constraint(exc: IntegrityError) -> str | None:
    """Return the name of the constraint an integrity error broke, when Postgres reports one."""
    diagnostics = getattr(exc.orig, "diag", None)
    name: str | None = getattr(diagnostics, "constraint_name", None)
    return name


def get_engine(request: Request) -> AsyncEngine | None:
    """FastAPI dependency returning the app's engine, or `None` without `DATABASE_URL`."""
    return cast("AsyncEngine | None", request.app.state.engine)


def get_session_factory(request: Request) -> async_sessionmaker[AsyncSession]:
    """FastAPI dependency returning the app's session factory.

    Raises:
        ServiceUnavailable: If the database is not configured.
    """
    sessions = cast("async_sessionmaker[AsyncSession] | None", request.app.state.sessions)
    if sessions is None:
        raise ServiceUnavailable("The database is not configured.")
    return sessions


def get_ai_session_factory(request: Request) -> async_sessionmaker[AsyncSession]:
    """FastAPI dependency returning the factory of the model-backed requests' sessions.

    Raises:
        ServiceUnavailable: If the database is not configured.
    """
    sessions = cast("async_sessionmaker[AsyncSession] | None", request.app.state.ai_sessions)
    if sessions is None:
        raise ServiceUnavailable("The database is not configured.")
    return sessions


def get_analytics_session_factory(request: Request) -> async_sessionmaker[AsyncSession]:
    """FastAPI dependency returning the factory whose sessions query the analytics views.

    Raises:
        ServiceUnavailable: If the database is not configured.
    """
    sessions = cast("async_sessionmaker[AsyncSession] | None", request.app.state.analytics_sessions)
    if sessions is None:
        raise ServiceUnavailable("The database is not configured.")
    return sessions


async def get_session(
    sessions: Annotated[async_sessionmaker[AsyncSession], Depends(get_session_factory)],
    context: ContextDep,
) -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: the signed-in user's session; it commits if the route returns normally.

    Raises:
        Unauthorized: If the request has no valid access token.
        ServiceUnavailable: If the database is not configured.
    """
    async with transaction(sessions, context) as session:
        yield session


EngineDep = Annotated[AsyncEngine | None, Depends(get_engine)]
SessionFactoryDep = Annotated[async_sessionmaker[AsyncSession], Depends(get_session_factory)]
AnalyticsSessionsDep = Annotated[
    async_sessionmaker[AsyncSession], Depends(get_analytics_session_factory)
]
AiSessionsDep = Annotated[async_sessionmaker[AsyncSession], Depends(get_ai_session_factory)]
# scope="function" commits before the response is sent, so a failed commit becomes an error
# response instead of a success the client cannot trust.
SessionDep = Annotated[AsyncSession, Depends(get_session, scope="function")]


def _with_scheme(url: str, scheme: str) -> str:
    if url_scheme(url) not in POSTGRES_URL_SCHEMES:
        raise ValueError("Unsupported database URL: use postgresql://user:password@host/db")
    return f"{scheme}://{url.partition('://')[2]}"
