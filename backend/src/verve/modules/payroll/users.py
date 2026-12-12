"""Who did what to payroll records: users as `UserRef`s, with their names."""

import uuid
from collections.abc import Iterable, Mapping

from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.rls import system_role
from verve.modules.identity.users import display_names
from verve.modules.payroll.schemas import UserRef


async def user_refs(
    session: AsyncSession, user_ids: Iterable[uuid.UUID | None]
) -> dict[uuid.UUID, UserRef]:
    """Return a `UserRef` for each of the given users, by id.

    Users are private to themselves and to admins, so the names are read as the system: the
    caller already sees the payroll record that names them, and a name is all that is read.
    """
    wanted = {user_id for user_id in user_ids if user_id is not None}
    if not wanted:
        return {}
    async with system_role(session):
        names = await display_names(session, wanted)
    return {user_id: UserRef(id=user_id, name=name) for user_id, name in names.items()}


def ref_of(refs: Mapping[uuid.UUID, UserRef], user_id: uuid.UUID | None) -> UserRef | None:
    """Return the `UserRef` of `user_id` from `refs`, or `None` when nobody is named."""
    return None if user_id is None else refs.get(user_id)
