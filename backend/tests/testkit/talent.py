"""The seeded company's talent rows, and sessions for raw-SQL tests of their policies.

The talent seed part gives every test the same starting point: the previous half's cycle closed
(every review completed, everyone with a manager on the 9-box) and the anchor's half active,
with Priya's review waiting for Arjun and Arjun's own self review still to write; goals with key
results; and posts by Meera and Kabir, one of them pinned, one for Engineering, one for the Pune
office, one scheduled and one draft.
"""

import random
import uuid
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date
from typing import Any, Final, LiteralString

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from testkit.databases import fetch_all
from testkit.rls import CHANGED, INSUFFICIENT_PRIVILEGE, REFUSED, UNCHANGED, sqlstate
from verve.core.clock import FrozenClock
from verve.core.context import RequestContext
from verve.core.db import make_session_factory, sqlalchemy_url
from verve.core.ids import IdFactory
from verve.core.rls import CONTEXT_KEY, enable_break_glass
from verve.core.security import Principal
from verve.modules.identity.schemas import Persona

# The eight tables of performance and announcements, children first.
TALENT_TABLES: Final = (
    "app.announcement_reactions",
    "app.announcements",
    "app.ninebox_placements",
    "app.reviews",
    "app.key_results",
    "app.goals",
    "app.review_cycles",
    "app.grades",
)


@dataclass(frozen=True, slots=True)
class TalentRows:
    """Ids of seeded talent rows the tests act on.

    Attributes:
        closed_cycle: The previous half's cycle.
        active_cycle: The anchor's half's cycle.
        priya_review: Priya's review in the active cycle: waiting for Arjun.
        arjun_review: Arjun's review in the active cycle: the self review is still to come.
        top_review: The review of the person at the top in the active cycle: HR writes it.
        priya_goal: One of Priya's goals.
        priya_key_result: A key result of that goal.
        pinned_post: The pinned important post, for everyone.
        department_post: The post for Engineering.
        location_post: The post for the Pune office.
        scheduled_post: The post scheduled after the anchor.
        draft_post: The draft.
    """

    closed_cycle: uuid.UUID
    active_cycle: uuid.UUID
    priya_review: uuid.UUID
    arjun_review: uuid.UUID
    top_review: uuid.UUID
    priya_goal: uuid.UUID
    priya_key_result: uuid.UUID
    pinned_post: uuid.UUID
    department_post: uuid.UUID
    location_post: uuid.UUID
    scheduled_post: uuid.UUID
    draft_post: uuid.UUID


def one(url: str, query: LiteralString, params: tuple[Any, ...] = ()) -> Any:
    """Return the single value of a query that must find exactly one row."""
    ((value,),) = fetch_all(url, query, params)
    return value


def talent_rows(owner_url: str, people: Mapping[Persona, Principal]) -> TalentRows:
    """Look up the seeded talent rows, as the schema owner."""
    priya, arjun = people[Persona.PRIYA], people[Persona.ARJUN]
    closed = one(owner_url, "SELECT id FROM app.review_cycles WHERE status = 'closed'")
    active = one(owner_url, "SELECT id FROM app.review_cycles WHERE status = 'active'")
    review = "SELECT id FROM app.reviews WHERE cycle_id = %s AND employee_id = %s"
    goal = one(
        owner_url,
        "SELECT id FROM app.goals WHERE employee_id = %s ORDER BY id LIMIT 1",
        (priya.employee_id,),
    )
    post = "SELECT id FROM app.announcements WHERE "
    return TalentRows(
        closed_cycle=closed,
        active_cycle=active,
        priya_review=one(owner_url, review, (active, priya.employee_id)),
        arjun_review=one(owner_url, review, (active, arjun.employee_id)),
        top_review=one(
            owner_url,
            "SELECT id FROM app.reviews WHERE cycle_id = %s AND reviewer_id IS NULL",
            (active,),
        ),
        priya_goal=goal,
        priya_key_result=one(
            owner_url,
            "SELECT id FROM app.key_results WHERE goal_id = %s ORDER BY sort_order LIMIT 1",
            (goal,),
        ),
        pinned_post=one(owner_url, post + "pinned AND status = 'published'"),
        department_post=one(owner_url, post + "audience = 'departments'"),
        location_post=one(owner_url, post + "audience = 'locations'"),
        scheduled_post=one(owner_url, post + "status = 'scheduled'"),
        draft_post=one(owner_url, post + "status = 'draft'"),
    )


@asynccontextmanager
async def one_connection(url: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Yield the application's session factory on a pool of one connection, reused by all."""
    clock = FrozenClock(date(2026, 10, 26))
    engine = create_async_engine(sqlalchemy_url(url), pool_size=1, max_overflow=0)
    try:
        yield make_session_factory(
            engine, clock=clock, ids=IdFactory(clock, random.Random(0), "test")
        )
    finally:
        await engine.dispose()


async def attempt(
    sessions: async_sessionmaker[AsyncSession],
    context: RequestContext | None,
    statement: str,
    params: Mapping[str, Any],
    *,
    break_glass: bool = False,
) -> str:
    """Run one statement for `context` in a transaction that is rolled back.

    Returns:
        `R` if it changed a row, `N` if it matched none, `D` if privileges or a policy refused it.
    """
    async with sessions() as session:
        session.info[CONTEXT_KEY] = context
        try:
            if break_glass:
                await enable_break_glass(session)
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
    sessions: async_sessionmaker[AsyncSession],
    context: RequestContext | None,
    table: str,
    *,
    break_glass: bool = False,
) -> int:
    """Count the rows of `table` that `context` sees, with break-glass on if asked."""
    async with sessions() as session:
        session.info[CONTEXT_KEY] = context
        try:
            if break_glass:
                await enable_break_glass(session)
            query = text(f"SELECT count(*) FROM {table}")  # noqa: S608 - the tests' own names
            count: int = (await session.execute(query)).scalar_one()
        finally:
            await session.rollback()
    return count
