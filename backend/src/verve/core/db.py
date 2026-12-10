"""Database access: async SQLAlchemy engines and sessions over psycopg.

Hosting providers hand out URLs as `postgresql://` or `postgres://`. SQLAlchemy needs the driver
in the scheme (`postgresql+psycopg://`), while psycopg itself wants the plain libpq form, so
both conversions live here.
"""

from collections.abc import AsyncIterator
from typing import Annotated, Final, cast

from fastapi import Depends, Request
from sqlalchemy import event
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import Session

from verve.core.clock import Clock
from verve.core.config import POSTGRES_URL_SCHEMES, url_scheme
from verve.core.errors import ServiceUnavailable
from verve.core.ids import IdFactory
from verve.core.models import stamp_entities

POOL_SIZE: Final = 5
MAX_OVERFLOW: Final = 5
POOL_TIMEOUT_SECONDS: Final = 10
CONNECT_TIMEOUT_SECONDS: Final = 5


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
    """The application's ORM session: every flush stamps ids and timestamps on entities."""


event.listen(AppSession, "before_flush", stamp_entities)


def make_engine(url: str) -> AsyncEngine:
    """Create an engine with a small, pre-pinged pool.

    The engine connects on first use, so the API starts even while the database is down.

    Args:
        url: A PostgreSQL URL in any of the accepted forms.

    Returns:
        The engine.
    """
    return create_async_engine(
        sqlalchemy_url(url),
        pool_pre_ping=True,
        pool_size=POOL_SIZE,
        max_overflow=MAX_OVERFLOW,
        pool_timeout=POOL_TIMEOUT_SECONDS,
        connect_args={"connect_timeout": CONNECT_TIMEOUT_SECONDS},
    )


def make_session_factory(
    engine: AsyncEngine, *, clock: Clock, ids: IdFactory
) -> async_sessionmaker[AsyncSession]:
    """Create the factory of `AppSession`s that carry the app's clock and id factory."""
    return async_sessionmaker(
        engine,
        sync_session_class=AppSession,
        expire_on_commit=False,
        info={"clock": clock, "ids": ids},
    )


def get_engine(request: Request) -> AsyncEngine | None:
    """FastAPI dependency returning the app's engine, or `None` without `DATABASE_URL`."""
    return cast("AsyncEngine | None", request.app.state.engine)


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: a session whose transaction commits if the route returns normally.

    Raises:
        ServiceUnavailable: If the database is not configured.
    """
    sessions = cast("async_sessionmaker[AsyncSession] | None", request.app.state.sessions)
    if sessions is None:
        raise ServiceUnavailable("The database is not configured.")
    async with sessions() as session, session.begin():
        yield session


EngineDep = Annotated[AsyncEngine | None, Depends(get_engine)]
# scope="function" commits before the response is sent, so a failed commit becomes an error
# response instead of a success the client cannot trust.
SessionDep = Annotated[AsyncSession, Depends(get_session, scope="function")]


def _with_scheme(url: str, scheme: str) -> str:
    if url_scheme(url) not in POSTGRES_URL_SCHEMES:
        raise ValueError("Unsupported database URL: use postgresql://user:password@host/db")
    return f"{scheme}://{url.partition('://')[2]}"
