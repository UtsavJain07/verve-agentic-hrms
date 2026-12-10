"""Sessions that act for a request context, for tests of row-level security and the audit log."""

import random
import uuid
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from datetime import date
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from testkit.databases import fetch_all
from verve.core.clock import Clock, FrozenClock
from verve.core.context import Channel, RequestContext
from verve.core.db import make_engine, make_session_factory
from verve.core.ids import IdFactory
from verve.core.rls import CONTEXT_KEY
from verve.core.security import Principal, Role
from verve.modules.identity.personas import PERSONA_EMAILS
from verve.modules.identity.schemas import Persona

INSUFFICIENT_PRIVILEGE: Final = "42501"
CHANGED: Final = "R"
UNCHANGED: Final = "N"
REFUSED: Final = "D"


@asynccontextmanager
async def sessions_on(
    url: str, clock: Clock | None = None
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Yield the application's session factory on `url`; the engine is disposed afterwards."""
    clock = clock if clock is not None else FrozenClock(date(2026, 10, 26))
    engine = make_engine(url)
    try:
        yield make_session_factory(
            engine, clock=clock, ids=IdFactory(clock, random.Random(0), "test")
        )
    finally:
        await engine.dispose()


def persona_principals(owner_url: str) -> dict[Persona, Principal]:
    """Return the seeded personas as principals, read as the schema owner."""
    rows = fetch_all(
        owner_url,
        "SELECT email::text, id, employee_id, role FROM app.users WHERE email = ANY(%s)",
        (list(PERSONA_EMAILS.values()),),
    )
    by_email = {
        email: Principal(user_id, employee_id, Role(role))
        for email, user_id, employee_id, role in rows
    }
    return {persona: by_email[email] for persona, email in PERSONA_EMAILS.items()}


def user_context(principal: Principal) -> RequestContext:
    """Return the context of a request from the web app by `principal`."""
    return RequestContext(principal=principal, channel=Channel.UI)


def sqlstate(error: DBAPIError) -> str | None:
    """Return the SQLSTATE of a database error."""
    code: str | None = getattr(error.orig, "sqlstate", None)
    return code


async def attempt(
    sessions: async_sessionmaker[AsyncSession],
    context: RequestContext | None,
    statement: str,
    params: Mapping[str, Any],
) -> str:
    """Run one statement for `context` in a transaction that is rolled back.

    Returns:
        `R` if it changed a row, `N` if it matched none, `D` if it was refused.
    """
    async with sessions() as session:
        session.info[CONTEXT_KEY] = context
        try:
            result = await session.execute(text(statement), params)
            changed = result.rowcount
        except DBAPIError as exc:
            if sqlstate(exc) != INSUFFICIENT_PRIVILEGE:
                raise
            return REFUSED
        finally:
            await session.rollback()
    return CHANGED if changed else UNCHANGED


async def visible_rows(
    sessions: async_sessionmaker[AsyncSession], context: RequestContext | None, table: str
) -> int:
    """Count the rows of `table` that `context` sees."""
    async with sessions() as session:
        session.info[CONTEXT_KEY] = context
        try:
            query = text(f"SELECT count(*) FROM {table}")  # noqa: S608 - names from the catalog
            count: int = (await session.execute(query)).scalar_one()
        finally:
            await session.rollback()
    return count


def new_id() -> uuid.UUID:
    """Return a random id for a row a test creates."""
    return uuid.uuid4()
