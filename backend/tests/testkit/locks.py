"""Changes held open mid-transaction, to test that concurrent changes take turns.

A test opens a change with `change_in_progress` and makes it, but does not commit yet: its locks
stay held. It then sends a second change through the API and waits with `until_waiting_or_done`.
A second change that takes the same lock waits until the first commits, and then sees it; one
that does not take it finishes at once, judged on data that is about to change.
"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Final

from sqlalchemy.ext.asyncio import AsyncSession

from testkit.databases import Database, fetch_all
from testkit.rls import persona_principals, sessions_on, user_context
from verve.core.clock import Clock
from verve.core.db import transaction
from verve.modules.identity.schemas import Persona

WAITING_FOR_A_LOCK: Final = (
    "SELECT count(*) FROM pg_stat_activity "
    "WHERE datname = current_database() AND wait_event_type = 'Lock'"
)
POLLS: Final = 250
POLL_SECONDS: Final = 0.02


@asynccontextmanager
async def change_in_progress(
    database: Database, persona: Persona, clock: Clock
) -> AsyncIterator[AsyncSession]:
    """Yield a session acting for `persona`, whose transaction commits when the block ends.

    Args:
        database: The company database; the session connects as the application does.
        persona: Who makes the change.
        clock: The clock the change is dated with, normally the app's.

    Yields:
        The session. What the block changes stays uncommitted, and locked, until the block ends.
    """
    principal = persona_principals(database.owner_url)[persona]
    async with (
        sessions_on(database.app_url, clock=clock) as sessions,
        transaction(sessions, user_context(principal)) as session,
    ):
        yield session


async def until_waiting_or_done(database: Database, request: asyncio.Task[Any]) -> None:
    """Return once `request` waits for a lock, or has finished without waiting.

    Args:
        database: The database the request uses.
        request: The running request.

    Raises:
        AssertionError: If the request does neither within five seconds.
    """
    for _ in range(POLLS):
        if request.done() or fetch_all(database.admin_url, WAITING_FOR_A_LOCK)[0][0]:
            return
        await asyncio.sleep(POLL_SECONDS)
    raise AssertionError("The request neither waited for a lock nor finished.")
