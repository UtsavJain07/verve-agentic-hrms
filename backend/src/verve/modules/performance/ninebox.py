"""The 9-box: calibrating people's performance and potential in a review cycle.

Managers see and place the people in their reporting subtree; HR sees and places everyone, and
admins see everyone but place only within their own subtree. Nobody is ever on their own board.
A board holds the people in scope reviewed in the cycle, and anyone already placed. Every
placement and move is audited with where the person was before.
"""

import uuid
from collections.abc import Sequence
from typing import Any, Final

from sqlalchemy import ColumnElement, Select, and_, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.errors import Forbidden, NotFound, PreconditionFailed, PreconditionRequired
from verve.core.etag import MISSING_IF_MATCH, STALE_VERSION, check_version
from verve.core.security import Principal, Role
from verve.modules.audit import service as audit
from verve.modules.org.cards import load_cards, sort_name
from verve.modules.org.models import Employee
from verve.modules.org.schemas import EmployeeCard
from verve.modules.performance.models import CycleStatus, ReviewStatus
from verve.modules.performance.models import NineBoxPlacement as PlacementRow
from verve.modules.performance.models import Review as ReviewRow
from verve.modules.performance.schemas import (
    NineBox,
    NineBoxCandidate,
    NineBoxPlace,
    NineBoxPlacement,
)
from verve.modules.performance.scope import below, subtree
from verve.modules.performance.service import CycleState, find_cycle

NO_SUCH_PERSON: Final = "There is no such person."
# The 9-box performance a completed review suggests, by the manager's rating.
SUGGESTED_PERFORMANCE: Final = {1: 1, 2: 1, 3: 2, 4: 3, 5: 3}
# Roles that see every board; HR also places anyone, admins only within their subtree.
SEE_ALL: Final = frozenset({Role.HR, Role.ADMIN})
PLACEMENT_FIELDS: Final = ("performance", "potential", "note")


class NineBoxOutOfScope(Forbidden):
    """The caller may not place this person: outside their subtree, or themselves (403)."""

    slug = "ninebox-out-of-scope"
    title = "Out of scope"


async def board(
    session: AsyncSession,
    principal: Principal,
    cycle_id: uuid.UUID,
    department_id: uuid.UUID | None,
) -> NineBox:
    """Return the caller's view of a cycle's 9-box.

    Args:
        session: The caller's session.
        principal: The caller.
        cycle_id: The cycle.
        department_id: Only people now in this department, if given.

    Returns:
        The people placed, and those reviewed in the cycle and not placed yet, by name.

    Raises:
        NotFound: If there is no such cycle.
    """
    cycle = await find_cycle(session, cycle_id)
    empty = NineBox(cycle_id=cycle.id, department_id=department_id, placements=[], unplaced=[])
    scope = _scope(principal)
    if scope is None:
        return empty
    if department_id is not None:
        scope = and_(scope, Employee.department_id == department_id)
    placed_rows = (
        await session.scalars(
            _by_name(select(PlacementRow), PlacementRow.employee_id, PlacementRow.id).where(
                PlacementRow.cycle_id == cycle.id, scope
            )
        )
    ).all()
    placed = select(PlacementRow.id).where(
        PlacementRow.cycle_id == ReviewRow.cycle_id,
        PlacementRow.employee_id == ReviewRow.employee_id,
    )
    review_rows = (
        await session.scalars(
            _by_name(select(ReviewRow), ReviewRow.employee_id, ReviewRow.id).where(
                ReviewRow.cycle_id == cycle.id, scope, ~placed.exists()
            )
        )
    ).all()
    people = [row.employee_id for row in placed_rows] + [row.employee_id for row in review_rows]
    cards = await load_cards(session, people)
    placeable = await _placeable(session, principal, people)
    return NineBox(
        cycle_id=cycle.id,
        department_id=department_id,
        placements=[
            placement_of(row, cards[row.employee_id], can_place=row.employee_id in placeable)
            for row in placed_rows
        ],
        unplaced=[
            NineBoxCandidate(
                employee=cards[row.employee_id],
                suggested_performance=_suggested(row),
                can_place=row.employee_id in placeable,
            )
            for row in review_rows
        ],
    )


async def place(  # noqa: PLR0913 - who and where, then the move and the version read
    session: AsyncSession,
    principal: Principal,
    cycle_id: uuid.UUID,
    employee_id: uuid.UUID,
    *,
    body: NineBoxPlace,
    expected_versions: frozenset[int] | None,
) -> NineBoxPlacement:
    """Place someone on a cycle's 9-box, or move them; the note stays unless it is sent.

    Args:
        session: The caller's session.
        principal: The caller.
        cycle_id: The cycle.
        employee_id: Who is placed.
        body: Where to, and why.
        expected_versions: The placement versions `If-Match` names; `None` without the header.

    Returns:
        The placement.

    Raises:
        NotFound: If there is no such cycle or person.
        CycleState: If the cycle is a draft.
        NineBoxOutOfScope: If the person is the caller, or outside what the caller may place.
        PreconditionRequired: If the person is already placed and `If-Match` is missing.
        PreconditionFailed: If the placement changed since the caller read it, or `If-Match`
            names a placement that does not exist.
    """
    cycle = await find_cycle(session, cycle_id)
    if cycle.status is CycleStatus.DRAFT:
        raise CycleState(f"{cycle.name} is a draft: people are placed once it is active.")
    employee = await session.get(Employee, employee_id)
    if employee is None:
        raise NotFound(NO_SUCH_PERSON)
    if employee.id == principal.employee_id:
        raise NineBoxOutOfScope("Nobody places themselves on the 9-box.")
    if employee.id not in await _placeable(session, principal, [employee.id]):
        raise NineBoxOutOfScope("You place only the people in your reporting subtree.")
    row = await session.scalar(
        select(PlacementRow).where(
            PlacementRow.cycle_id == cycle.id, PlacementRow.employee_id == employee.id
        )
    )
    if row is None:
        if expected_versions is not None:
            raise PreconditionFailed(STALE_VERSION)
        row = await _first_placement(session, principal, cycle.id, employee.id, body)
    else:
        if expected_versions is None:
            raise PreconditionRequired(MISSING_IF_MATCH)
        check_version(expected_versions, row.version)
        await _move(session, principal, row, body)
    card = (await load_cards(session, [employee.id]))[employee.id]
    return placement_of(row, card, can_place=True)


def placement_of(row: PlacementRow, card: EmployeeCard, *, can_place: bool) -> NineBoxPlacement:
    """Return the API body of a placement."""
    return NineBoxPlacement(
        id=row.id,
        cycle_id=row.cycle_id,
        employee=card,
        performance=row.performance,
        potential=row.potential,
        note=row.note,
        can_place=can_place,
        placed_at=row.updated_at,
        version=row.version,
    )


def _scope(principal: Principal) -> ColumnElement[bool] | None:
    """Return the condition "on the caller's board" over `Employee`, or `None` for nobody."""
    me = principal.employee_id
    not_me = true() if me is None else Employee.id != me
    if principal.role in SEE_ALL:
        return not_me
    if me is None:
        return None
    return Employee.id.in_(subtree(me))


def _by_name(query: Select[Any], person: Any, row_id: Any) -> Select[Any]:
    """Join the people of `query` and order it by their names, then by `row_id`."""
    return query.join(Employee, Employee.id == person).order_by(sort_name(), row_id)


async def _placeable(
    session: AsyncSession, principal: Principal, people: Sequence[uuid.UUID]
) -> set[uuid.UUID]:
    """Return those of `people` the caller may place: their subtree, or (HR) anyone but them."""
    others = set(people) - {principal.employee_id} if principal.employee_id else set(people)
    if principal.role is Role.HR:
        return others
    return await below(session, principal.employee_id, others)


def _suggested(review: ReviewRow) -> int | None:
    if review.status is not ReviewStatus.COMPLETED or review.manager_rating is None:
        return None
    return SUGGESTED_PERFORMANCE[review.manager_rating]


async def _first_placement(
    session: AsyncSession,
    principal: Principal,
    cycle_id: uuid.UUID,
    employee_id: uuid.UUID,
    body: NineBoxPlace,
) -> PlacementRow:
    row = PlacementRow(
        cycle_id=cycle_id,
        employee_id=employee_id,
        performance=body.performance,
        potential=body.potential,
        note=body.note,
        placed_by=principal.user_id,
    )
    session.add(row)
    await session.flush()
    await audit.record(
        session,
        action="ninebox.placed",
        entity_type="ninebox_placement",
        entity_id=row.id,
        after={"cycle_id": cycle_id, "employee_id": employee_id, **_snapshot(row)},
    )
    return row


async def _move(
    session: AsyncSession, principal: Principal, row: PlacementRow, body: NineBoxPlace
) -> None:
    before = _snapshot(row)
    row.performance = body.performance
    row.potential = body.potential
    if "note" in body.model_fields_set:
        row.note = body.note
    old, new = audit.changed_fields(before, _snapshot(row))
    if not new:
        return
    row.placed_by = principal.user_id
    await session.flush()
    await audit.record(
        session,
        action="ninebox.placed",
        entity_type="ninebox_placement",
        entity_id=row.id,
        before={"employee_id": row.employee_id, **old},
        after={"employee_id": row.employee_id, **new},
    )


def _snapshot(row: PlacementRow) -> dict[str, Any]:
    return {field: getattr(row, field) for field in PLACEMENT_FIELDS}
