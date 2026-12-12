"""Who is below whom: the reporting subtree that goals, reviews and the 9-box are scoped by.

Row-level security already limits what a caller reads. The services also need to know, before
they write, whether a person is in the caller's subtree, so that a refusal is a clear 403 rather
than a row the database turns away.
"""

import uuid
from collections.abc import Iterable

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from verve.modules.org.models import ReportingClosure


def subtree(manager_id: uuid.UUID) -> Select[uuid.UUID]:
    """Return a query of everyone below `manager_id`, directly or not (not `manager_id`)."""
    return select(ReportingClosure.descendant_id).where(
        ReportingClosure.ancestor_id == manager_id, ReportingClosure.depth > 0
    )


async def below(
    session: AsyncSession, manager_id: uuid.UUID | None, people: Iterable[uuid.UUID]
) -> set[uuid.UUID]:
    """Return those of `people` who are below `manager_id`, directly or not.

    Args:
        session: Any signed-in session; everyone may read the reporting hierarchy.
        manager_id: The manager, or `None` for someone without an employee record.
        people: The people to look up.

    Returns:
        The people of `people` in the manager's reporting subtree.
    """
    wanted = set(people)
    if manager_id is None or not wanted:
        return set()
    rows = await session.scalars(
        subtree(manager_id).where(ReportingClosure.descendant_id.in_(wanted))
    )
    return set(rows)
