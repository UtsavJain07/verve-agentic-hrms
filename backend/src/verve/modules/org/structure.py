"""The org structure: the org chart, departments and offices.

The org chart is read from the reporting closure table: one indexed query returns a person and
everyone below them down to the requested depth. People who have left are not in the chart.

Departments form a tree too. Moves of departments take turns under a lock, because two moves
that are each fine can make a loop together. A department head must be staying: naming one
locks their row, as an exit does, so the two cannot pass each other.
"""

import uuid
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import date
from typing import Final

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from verve.core.db import violated_constraint
from verve.core.errors import Conflict, NotFound, ValidationFailed
from verve.core.etag import check_version
from verve.modules.audit import service as audit
from verve.modules.org.cards import (
    CURRENT_STATUSES,
    card_from_row,
    card_query,
    employed_on,
    load_cards,
    sort_name,
)
from verve.modules.org.models import Department as DepartmentRow
from verve.modules.org.models import Employee, ReportingClosure
from verve.modules.org.models import Location as LocationRow
from verve.modules.org.schemas import (
    Department,
    DepartmentCreate,
    DepartmentUpdate,
    EmployeeCard,
    Location,
    LocationCreate,
    OrgNode,
)
from verve.modules.org.tiles import tile_color

DEFAULT_TREE_DEPTH: Final = 2
MAX_TREE_DEPTH: Final = 6
NO_SUCH_DEPARTMENT: Final = "There is no such department."
# The key of the lock that makes department moves take turns (see `_lock_department_tree`).
DEPARTMENT_TREE_LOCK: Final = "verve.departments"


async def org_tree(session: AsyncSession, root_id: uuid.UUID | None, depth: int) -> OrgNode:
    """Return a person and the people below them, `depth` levels down.

    Args:
        session: The signed-in user's session.
        root_id: The person at the top; by default the top of the org (the person without a
            manager who has the most people below them).
        depth: How many levels of reports to include, 1-6. People at the last level say
            whether they have reports of their own (`has_more`).

    Returns:
        The tree.

    Raises:
        NotFound: If the org is empty, or the root does not exist or has left.
    """
    root = root_id if root_id is not None else await top_of_org(session)
    if root is None:
        raise NotFound("The org has no people yet.")
    # One level more than asked tells which people at the last level have reports.
    rows = (
        await session.execute(
            card_query()
            .add_columns(ReportingClosure.depth.label("level"))
            .join(ReportingClosure, ReportingClosure.descendant_id == Employee.id)
            .where(
                ReportingClosure.ancestor_id == root,
                ReportingClosure.depth <= depth + 1,
                Employee.status.in_(CURRENT_STATUSES),
            )
            .order_by(sort_name(), Employee.id)
        )
    ).all()
    cards: dict[uuid.UUID, EmployeeCard] = {}
    levels: dict[uuid.UUID, int] = {}
    reports: defaultdict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
    for row in rows:
        cards[row.Employee.id] = card_from_row(row)
        levels[row.Employee.id] = row.level
        if row.level > 0 and row.Employee.manager_id is not None:
            reports[row.Employee.manager_id].append(row.Employee.id)
    if root not in cards:
        raise NotFound("There is no such employee, or they have left.")
    return _node(root, cards, levels, reports, depth)


def _node(
    person: uuid.UUID,
    cards: Mapping[uuid.UUID, EmployeeCard],
    levels: Mapping[uuid.UUID, int],
    reports: Mapping[uuid.UUID, list[uuid.UUID]],
    depth: int,
) -> OrgNode:
    below = reports.get(person, [])
    if levels[person] >= depth:
        return OrgNode(employee=cards[person], children=[], has_more=bool(below))
    children = [_node(child, cards, levels, reports, depth) for child in below]
    return OrgNode(employee=cards[person], children=children, has_more=False)


async def top_of_org(session: AsyncSession) -> uuid.UUID | None:
    """Return the person without a manager who has the most people below them."""
    return await session.scalar(
        select(Employee.id)
        .join(ReportingClosure, ReportingClosure.ancestor_id == Employee.id)
        .where(Employee.manager_id.is_(None), Employee.status.in_(CURRENT_STATUSES))
        .group_by(Employee.id, Employee.code)
        .order_by(func.count().desc(), Employee.code)
        .limit(1)
    )


async def list_departments(session: AsyncSession, today: date) -> list[Department]:
    """Return every department by name, with its head and its headcount on `today`."""
    rows = (await session.scalars(select(DepartmentRow).order_by(DepartmentRow.name))).all()
    return await _departments(session, rows, today)


async def get_department(
    session: AsyncSession, department_id: uuid.UUID, today: date
) -> Department:
    """Return one department, with its headcount on `today`.

    Raises:
        NotFound: If there is no such department.
    """
    row = await session.get(DepartmentRow, department_id)
    if row is None:
        raise NotFound(NO_SUCH_DEPARTMENT)
    return (await _departments(session, [row], today))[0]


async def create_department(
    session: AsyncSession, new: DepartmentCreate, today: date
) -> Department:
    """Create a department.

    Raises:
        ValidationFailed: If the parent does not exist, or the head does not exist or is
            leaving.
        Conflict: If the code is taken.
    """
    if new.parent_id is not None:
        await _parent(session, new.parent_id)
    if new.head_employee_id is not None:
        await _head(session, new.head_employee_id)
    department = DepartmentRow(
        name=new.name,
        code=new.code,
        parent_id=new.parent_id,
        head_employee_id=new.head_employee_id,
        hue=new.hue,
    )
    session.add(department)
    try:
        await session.flush()
    except IntegrityError as exc:
        if violated_constraint(exc) == "uq_departments_code":
            raise Conflict(f"The department code {new.code} is taken.") from exc
        raise
    await audit.record(
        session,
        action="department.created",
        entity_type="department",
        entity_id=department.id,
        after=new.model_dump(),
    )
    return await get_department(session, department.id, today)


async def update_department(
    session: AsyncSession,
    department_id: uuid.UUID,
    change: DepartmentUpdate,
    expected_versions: frozenset[int],
    today: date,
) -> Department:
    """Rename a department, move it, change its head or its colour.

    A new colour also recolours the tiles of everyone in the department.

    Raises:
        NotFound: If there is no such department.
        PreconditionFailed: If it changed since the caller read it.
        ValidationFailed: If the parent or head does not exist, the head is leaving, or the
            move makes a loop.
    """
    department = await session.get(DepartmentRow, department_id)
    if department is None:
        raise NotFound(NO_SUCH_DEPARTMENT)
    check_version(expected_versions, department.version)
    fields = sorted(change.model_fields_set)
    if change.parent_id is not None:
        await _check_parent(session, department, change.parent_id)
    if change.head_employee_id is not None:
        await _head(session, change.head_employee_id)
    before = {field: getattr(department, field) for field in fields}
    for field in fields:
        setattr(department, field, getattr(change, field))
    old, new = audit.changed_fields(before, {field: getattr(department, field) for field in fields})
    if new:
        if "hue" in new:
            await _recolor(session, department)
        await session.flush()
        await audit.record(
            session,
            action="department.updated",
            entity_type="department",
            entity_id=department.id,
            before=old,
            after=new,
        )
    return await get_department(session, department.id, today)


async def list_locations(session: AsyncSession, today: date) -> list[Location]:
    """Return every office by name, with its headcount on `today`."""
    rows = (await session.scalars(select(LocationRow).order_by(LocationRow.name))).all()
    counts = await _headcounts(session, Employee.location_id, today)
    return [_location(row, counts.get(row.id, 0)) for row in rows]


async def create_location(session: AsyncSession, new: LocationCreate) -> Location:
    """Create an office."""
    location = LocationRow(
        name=new.name, city=new.city, state_code=new.state_code, timezone=new.timezone
    )
    session.add(location)
    await session.flush()
    await audit.record(
        session,
        action="location.created",
        entity_type="location",
        entity_id=location.id,
        after=new.model_dump(),
    )
    return _location(location, 0)


async def _departments(
    session: AsyncSession, rows: Sequence[DepartmentRow], today: date
) -> list[Department]:
    counts = await _headcounts(session, Employee.department_id, today)
    joining = await _joining(session, today)
    heads = await load_cards(
        session, [row.head_employee_id for row in rows if row.head_employee_id is not None]
    )
    return [
        Department(
            id=row.id,
            name=row.name,
            code=row.code,
            parent_id=row.parent_id,
            head=heads.get(row.head_employee_id) if row.head_employee_id is not None else None,
            hue=row.hue,
            headcount=counts.get(row.id, 0),
            joining=joining.get(row.id, 0),
            version=row.version,
        )
        for row in rows
    ]


async def _headcounts(
    session: AsyncSession, column: InstrumentedAttribute[uuid.UUID], today: date
) -> dict[uuid.UUID, int]:
    """Return how many people each department or office employs on `today` (`employed_on`)."""
    rows = await session.execute(
        select(column, func.count()).where(employed_on(today)).group_by(column)
    )
    return dict(rows.all())


async def _joining(session: AsyncSession, today: date) -> dict[uuid.UUID, int]:
    """Return how many people hired into each department start after `today`."""
    rows = await session.execute(
        select(Employee.department_id, func.count())
        .where(Employee.join_date > today, Employee.status.in_(CURRENT_STATUSES))
        .group_by(Employee.department_id)
    )
    return dict(rows.all())


async def _parent(session: AsyncSession, parent_id: uuid.UUID) -> DepartmentRow:
    parent = await session.get(DepartmentRow, parent_id)
    if parent is None:
        raise ValidationFailed.for_field("/body/parent_id", "There is no such parent department.")
    return parent


async def _check_parent(
    session: AsyncSession, department: DepartmentRow, parent_id: uuid.UUID
) -> None:
    """Refuse a parent that is the department itself or one of its sub-departments."""
    await _lock_department_tree(session)
    # Every department above the new parent is read after the lock, so the walk sees the moves
    # committed before it.
    current: DepartmentRow | None = await _parent(session, parent_id)
    seen: set[uuid.UUID] = set()
    while current is not None and current.id not in seen:
        if current.id == department.id:
            raise ValidationFailed.for_field(
                "/body/parent_id", "A department cannot be inside itself."
            )
        seen.add(current.id)
        above = current.parent_id
        current = None if above is None else await session.get(DepartmentRow, above)


async def _lock_department_tree(session: AsyncSession) -> None:
    """Make department moves take turns until the transaction ends.

    Two moves that are each fine can make a loop together: one puts A under B while the other
    puts B under A. Each checks the tree before the other commits, so both would pass. Under
    this lock the second check waits for the first move to commit, and then sees it.
    """
    lock_key = func.hashtextextended(DEPARTMENT_TREE_LOCK, 0)
    await session.execute(select(func.pg_advisory_xact_lock(lock_key)))


async def _head(session: AsyncSession, employee_id: uuid.UUID) -> None:
    """Refuse a head who does not exist, has left or is leaving.

    The person's row is locked until the transaction ends, as an exit locks the person leaving.
    An exit checks that the person heads no department, so naming them head at the same moment
    must wait for the exit, and then see it (or the exit waits, and sees the new head).
    """
    pointer = "/body/head_employee_id"
    head = await session.get(Employee, employee_id, with_for_update=True)
    if head is None or head.status not in CURRENT_STATUSES:
        raise ValidationFailed.for_field(pointer, "The head does not exist or has left.")
    if head.exit_date is not None:
        raise ValidationFailed.for_field(
            pointer,
            f"This person is leaving (last day {head.exit_date.isoformat()}): "
            "choose a head who is staying.",
        )


async def _recolor(session: AsyncSession, department: DepartmentRow) -> None:
    people = await session.scalars(select(Employee).where(Employee.department_id == department.id))
    for person in people:
        person.tile_color = tile_color(department.hue, person.code)


def _location(row: LocationRow, headcount: int) -> Location:
    return Location(
        id=row.id,
        name=row.name,
        city=row.city,
        state_code=row.state_code,
        timezone=row.timezone,
        headcount=headcount,
    )
