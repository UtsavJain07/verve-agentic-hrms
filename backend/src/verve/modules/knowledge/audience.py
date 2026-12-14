"""Who a policy is for, checked on the way in and copied onto every passage.

An audience is three lists: roles (of `employee`, `manager`, `hr` and `admin`), departments and
offices. Each empty list means everyone for that dimension; a reader matches every list that is
not empty, which row-level security checks on documents and, from the copies, on passages. The
lists are kept without repeats and in a fixed order (roles in `Role` order, places by id), so an
unchanged audience compares equal. Departments and offices cannot carry foreign keys inside an
array, so they are checked here: one that does not exist is 422 `audience-invalid`.

The copies on passages change only inside `system_role()`, after the caller's permission was
checked, and in the same transaction as the document, which the caller has locked by changing it.
"""

import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.rls import system_role
from verve.core.security import Role
from verve.modules.knowledge.errors import AudienceInvalid
from verve.modules.knowledge.limits import MAX_AUDIENCE_PLACES
from verve.modules.knowledge.models import DocumentChunkRow, DocumentRow
from verve.modules.knowledge.schemas import Audience, AudienceRef
from verve.modules.org.models import Department, Location

ROLE_ORDER: Final = tuple(Role)
ROLES_FIELD: Final = "audience_roles"
DEPARTMENTS_FIELD: Final = "audience_department_ids"
LOCATIONS_FIELD: Final = "audience_location_ids"


@dataclass(frozen=True, slots=True)
class Acl:
    """An audience as the tables keep it.

    Attributes:
        roles: The roles' values, in `Role` order; empty for every role.
        departments: The departments' ids, sorted; empty for every department.
        locations: The offices' ids, sorted; empty for every office.
    """

    roles: tuple[str, ...] = ()
    departments: tuple[uuid.UUID, ...] = ()
    locations: tuple[uuid.UUID, ...] = ()

    @classmethod
    def of(cls, document: DocumentRow) -> "Acl":
        """Return a document's audience."""
        return cls(
            tuple(document.acl_roles),
            tuple(document.acl_departments),
            tuple(document.acl_locations),
        )

    def apply_to(self, document: DocumentRow) -> None:
        """Set a document's arrays to this audience."""
        document.acl_roles = list(self.roles)
        document.acl_departments = list(self.departments)
        document.acl_locations = list(self.locations)


async def checked_acl(
    session: AsyncSession,
    *,
    roles: Iterable[Role | str],
    department_ids: Iterable[uuid.UUID],
    location_ids: Iterable[uuid.UUID],
    pointer: str = "/body",
) -> Acl:
    """Return an audience without repeats, in order, once its places are known to exist.

    Args:
        session: The caller's session.
        roles: The roles it is for.
        department_ids: The departments it is for.
        location_ids: The offices it is for.
        pointer: Where the request's fields are, for the error's field pointers.

    Returns:
        The audience.

    Raises:
        AudienceInvalid: If it names more than 20 departments or offices, or one that does not
            exist.
    """
    wanted = {Role(role) for role in roles}
    departments = sorted(set(department_ids), key=str)
    locations = sorted(set(location_ids), key=str)
    await _check_places(session, Department, departments, f"{pointer}/{DEPARTMENTS_FIELD}")
    await _check_places(session, Location, locations, f"{pointer}/{LOCATIONS_FIELD}")
    return Acl(
        roles=tuple(role.value for role in ROLE_ORDER if role in wanted),
        departments=tuple(departments),
        locations=tuple(locations),
    )


async def copy_to_passages(session: AsyncSession, document: DocumentRow) -> None:
    """Give every passage of every version of the document the document's audience."""
    async with system_role(session):
        await session.execute(
            update(DocumentChunkRow)
            .where(DocumentChunkRow.document_id == document.id)
            .values(
                acl_roles=list(document.acl_roles),
                acl_departments=list(document.acl_departments),
                acl_locations=list(document.acl_locations),
            ),
            execution_options={"synchronize_session": False},
        )


async def audiences(
    session: AsyncSession, documents: Sequence[DocumentRow]
) -> Mapping[uuid.UUID, Audience]:
    """Return each document's audience with the names of its departments and offices.

    The names are read as the system: the caller already sees the documents that name them.
    """
    department_ids = {place for row in documents for place in row.acl_departments}
    location_ids = {place for row in documents for place in row.acl_locations}
    async with system_role(session):
        departments = await _names(session, Department, department_ids)
        locations = await _names(session, Location, location_ids)
    return {
        row.id: Audience(
            roles=[Role(role) for role in row.acl_roles],
            departments=_refs(row.acl_departments, departments),
            locations=_refs(row.acl_locations, locations),
        )
        for row in documents
    }


async def _check_places(
    session: AsyncSession,
    table: type[Department] | type[Location],
    ids: Sequence[uuid.UUID],
    pointer: str,
) -> None:
    what = "department" if table is Department else "office"
    if len(ids) > MAX_AUDIENCE_PLACES:
        raise AudienceInvalid.for_field(
            pointer, f"An audience names at most {MAX_AUDIENCE_PLACES} {what}s."
        )
    if not ids:
        return
    async with system_role(session):
        found = set(await session.scalars(select(table.id).where(table.id.in_(ids))))
    missing = [str(place) for place in ids if place not in found]
    if missing:
        raise AudienceInvalid.for_field(
            pointer, f"There is no {what} with the id {', '.join(missing)}."
        )


async def _names(
    session: AsyncSession, table: type[Department] | type[Location], ids: set[uuid.UUID]
) -> dict[uuid.UUID, str]:
    if not ids:
        return {}
    rows = await session.execute(select(table.id, table.name).where(table.id.in_(ids)))
    return {row.id: row.name for row in rows}


def _refs(ids: Sequence[uuid.UUID], names: Mapping[uuid.UUID, str]) -> list[AudienceRef]:
    return [AudienceRef(id=place, name=names[place]) for place in ids if place in names]
