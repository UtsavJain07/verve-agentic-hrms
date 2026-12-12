"""Goals and their key results.

The owner, their managers up the line and HR set and change goals; admins only read other
people's. Row-level security decides who sees a goal, and this module checks who may change one
before it writes, so a refusal is a 403 rather than a row the database turns away. A key result's
progress is how far its current value has moved from the start towards the target, and a goal's
is the mean of its key results'; both are worked out when read (see `progress`). Every change is
audited.
"""

import uuid
from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import date
from decimal import Decimal
from typing import Any, Final

from sqlalchemy import func, literal, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.errors import Forbidden, NotFound, ValidationFailed
from verve.core.etag import check_version
from verve.core.pagination import decode_cursor, key_date, key_uuid, page_of
from verve.core.security import Principal, Role
from verve.modules.audit import service as audit
from verve.modules.org.cards import load_cards
from verve.modules.org.models import Employee, EmployeeStatus
from verve.modules.org.schemas import EmployeeCard
from verve.modules.performance.models import Goal as GoalRow
from verve.modules.performance.models import GoalStatus
from verve.modules.performance.models import KeyResult as KeyResultRow
from verve.modules.performance.models import ReviewCycle as CycleRow
from verve.modules.performance.progress import goal_progress, key_result_progress
from verve.modules.performance.schemas import (
    Goal,
    GoalCreate,
    GoalScope,
    GoalUpdate,
    KeyResult,
    KeyResultCreate,
    KeyResultUpdate,
)
from verve.modules.performance.scope import below, subtree

GOALS_LISTING: Final = "goals:due"
# Goals without a due date come after every dated one.
NO_DUE_DATE: Final = date.max
GOAL_FIELDS: Final = ("title", "description", "cycle_id", "due_on", "status")
KEY_RESULT_FIELDS: Final = (
    "title",
    "start_value",
    "target_value",
    "current_value",
    "unit",
    "sort_order",
)
# Key-result values are shown as the database keeps them: with two decimals.
CENTS: Final = Decimal("0.01")
NO_SUCH_GOAL: Final = "There is no such goal."
NO_SUCH_KEY_RESULT: Final = "There is no such key result."
NOT_YOURS: Final = (
    "You may change your own goals and those of the people below you; HR changes anyone's."
)


# Reading


async def list_goals(  # noqa: PLR0913 - the listing's filters and page
    session: AsyncSession,
    principal: Principal,
    *,
    employee_id: uuid.UUID | None,
    cycle_id: uuid.UUID | None,
    scope: GoalScope | None,
    cursor: str | None,
    limit: int,
) -> tuple[list[Goal], str | None]:
    """Return one page of goals, the soonest due first (undated last).

    Row-level security decides which goals the caller sees; the filters only narrow them.

    Args:
        session: The caller's session.
        principal: The caller.
        employee_id: Only this person's goals.
        cycle_id: Only the goals of this cycle.
        scope: `mine`, `team` (the caller's reporting subtree) or `all`; `mine` when neither it
            nor `employee_id` is given.
        cursor: Where the previous page ended.
        limit: The page size.

    Returns:
        The goals of the page, and the cursor of the next page or `None`.
    """
    if scope is None:
        scope = "mine" if employee_id is None else "all"
    query = select(GoalRow)
    if scope != "all":
        if principal.employee_id is None:
            return [], None
        if scope == "mine":
            query = query.where(GoalRow.employee_id == principal.employee_id)
        else:
            query = query.where(GoalRow.employee_id.in_(subtree(principal.employee_id)))
    if employee_id is not None:
        query = query.where(GoalRow.employee_id == employee_id)
    if cycle_id is not None:
        query = query.where(GoalRow.cycle_id == cycle_id)
    due = func.coalesce(GoalRow.due_on, literal(NO_DUE_DATE))
    if cursor is not None:
        after_due, after_id = decode_cursor(cursor, GOALS_LISTING, (key_date, key_uuid))
        query = query.where(tuple_(due, GoalRow.id) > tuple_(literal(after_due), literal(after_id)))
    rows = (await session.scalars(query.order_by(due, GoalRow.id).limit(limit + 1))).all()
    page, next_cursor = page_of(rows, limit, GOALS_LISTING, _goal_key)
    return await to_goals(session, principal, page), next_cursor


async def get_goal(session: AsyncSession, principal: Principal, goal_id: uuid.UUID) -> Goal:
    """Return one goal the caller may see, with its key results.

    Raises:
        NotFound: If there is no such goal, or the caller may not see it.
    """
    row = await _goal_row(session, goal_id)
    return (await to_goals(session, principal, [row]))[0]


async def to_goals(
    session: AsyncSession, principal: Principal, rows: Sequence[GoalRow]
) -> list[Goal]:
    """Return the response bodies of goals, with their owners, key results and progress."""
    if not rows:
        return []
    key_results: dict[uuid.UUID, list[KeyResultRow]] = defaultdict(list)
    found = await session.scalars(
        select(KeyResultRow)
        .where(KeyResultRow.goal_id.in_([row.id for row in rows]))
        .order_by(KeyResultRow.sort_order, KeyResultRow.id)
    )
    for key_result in found:
        key_results[key_result.goal_id].append(key_result)
    owners = {row.employee_id for row in rows}
    cards = await load_cards(session, owners)
    editable = await _editable(session, principal, owners)
    return [
        _goal_of(row, cards[row.employee_id], key_results[row.id], row.employee_id in editable)
        for row in rows
    ]


def key_result_of(row: KeyResultRow) -> KeyResult:
    """Return the response body of a key result, with its progress."""
    return KeyResult(
        id=row.id,
        goal_id=row.goal_id,
        title=row.title,
        start_value=row.start_value.quantize(CENTS),
        target_value=row.target_value.quantize(CENTS),
        current_value=row.current_value.quantize(CENTS),
        unit=row.unit,
        sort_order=row.sort_order,
        progress=key_result_progress(row.start_value, row.target_value, row.current_value),
        version=row.version,
    )


def _goal_of(
    row: GoalRow, owner: EmployeeCard, key_results: Sequence[KeyResultRow], can_edit: bool
) -> Goal:
    return Goal(
        id=row.id,
        employee=owner,
        cycle_id=row.cycle_id,
        title=row.title,
        description=row.description,
        status=row.status,
        due_on=row.due_on,
        progress=goal_progress(
            (kr.start_value, kr.target_value, kr.current_value) for kr in key_results
        ),
        key_results=[key_result_of(key_result) for key_result in key_results],
        can_edit=can_edit,
        created_at=row.created_at,
        updated_at=row.updated_at,
        version=row.version,
    )


def _goal_key(row: GoalRow) -> tuple[str, str]:
    return (row.due_on or NO_DUE_DATE).isoformat(), str(row.id)


# Goals


async def create_goal(session: AsyncSession, principal: Principal, goal: GoalCreate) -> Goal:
    """Set a goal for oneself, someone below one, or (HR) anyone.

    Raises:
        ValidationFailed: If the caller names nobody and has no employee record, the person or
            the cycle does not exist, or the person has left.
        Forbidden: If the caller may not set goals for that person.
    """
    employee_id = goal.employee_id or principal.employee_id
    if employee_id is None:
        raise ValidationFailed.for_field(
            "/body/employee_id", "You have no employee record: name whose goal it is."
        )
    owner = await session.get(Employee, employee_id)
    if owner is None:
        raise ValidationFailed.for_field("/body/employee_id", "There is no such employee.")
    if owner.status is EmployeeStatus.EXITED:
        raise ValidationFailed.for_field("/body/employee_id", "This person has left.")
    if not await may_change(session, principal, employee_id):
        raise Forbidden(NOT_YOURS)
    if goal.cycle_id is not None:
        await _check_cycle(session, goal.cycle_id)
    row = GoalRow(
        employee_id=employee_id,
        cycle_id=goal.cycle_id,
        title=goal.title,
        description=goal.description,
        status=GoalStatus.ACTIVE,
        due_on=goal.due_on,
        created_by=principal.user_id,
    )
    session.add(row)
    await session.flush()
    await audit.record(
        session,
        action="goal.created",
        entity_type="goal",
        entity_id=row.id,
        after={"employee_id": employee_id} | _snapshot(row, GOAL_FIELDS),
    )
    return (await to_goals(session, principal, [row]))[0]


async def update_goal(
    session: AsyncSession,
    principal: Principal,
    goal_id: uuid.UUID,
    change: GoalUpdate,
    expected_versions: frozenset[int],
) -> Goal:
    """Change a goal, or mark it done or dropped; only the fields sent change.

    Raises:
        NotFound: If there is no such goal, or the caller may not see it.
        Forbidden: If the caller may see the goal but not change it.
        PreconditionFailed: If the goal changed since the caller read it.
        ValidationFailed: If the new cycle does not exist.
    """
    row = await _goal_row(session, goal_id)
    if not await may_change(session, principal, row.employee_id):
        raise Forbidden(NOT_YOURS)
    check_version(expected_versions, row.version)
    fields = sorted(change.model_fields_set)
    if change.cycle_id is not None and change.cycle_id != row.cycle_id:
        await _check_cycle(session, change.cycle_id)
    before = _snapshot(row, fields)
    for field in fields:
        setattr(row, field, getattr(change, field))
    old, new = audit.changed_fields(before, _snapshot(row, fields))
    if new:
        await session.flush()
        await audit.record(
            session,
            action="goal.updated",
            entity_type="goal",
            entity_id=row.id,
            before=old,
            after=new,
        )
    return (await to_goals(session, principal, [row]))[0]


# Key results


async def create_key_result(
    session: AsyncSession, principal: Principal, goal_id: uuid.UUID, key_result: KeyResultCreate
) -> KeyResult:
    """Add a key result to a goal, after the others unless its place is given.

    Raises:
        NotFound: If there is no such goal, or the caller may not see it.
        Forbidden: If the caller may see the goal but not change it.
    """
    goal = await _goal_row(session, goal_id)
    if not await may_change(session, principal, goal.employee_id):
        raise Forbidden(NOT_YOURS)
    sort_order = key_result.sort_order
    if sort_order is None:
        last = await session.scalar(
            select(func.max(KeyResultRow.sort_order)).where(KeyResultRow.goal_id == goal.id)
        )
        sort_order = 0 if last is None else last + 1
    current = key_result.current_value
    row = KeyResultRow(
        goal_id=goal.id,
        title=key_result.title,
        start_value=key_result.start_value,
        target_value=key_result.target_value,
        current_value=key_result.start_value if current is None else current,
        unit=key_result.unit,
        sort_order=sort_order,
    )
    session.add(row)
    await session.flush()
    await audit.record(
        session,
        action="key_result.created",
        entity_type="key_result",
        entity_id=row.id,
        after={"goal_id": goal.id} | _snapshot(row, KEY_RESULT_FIELDS),
    )
    return key_result_of(row)


async def update_key_result(
    session: AsyncSession,
    principal: Principal,
    key_result_id: uuid.UUID,
    change: KeyResultUpdate,
    expected_versions: frozenset[int],
) -> KeyResult:
    """Change a key result; a check-in changes only its current value.

    Raises:
        NotFound: If there is no such key result, or the caller may not see its goal.
        Forbidden: If the caller may see the goal but not change it.
        PreconditionFailed: If the key result changed since the caller read it.
        ValidationFailed: If the start and the target would be equal.
    """
    row = await session.get(KeyResultRow, key_result_id)
    if row is None:
        raise NotFound(NO_SUCH_KEY_RESULT)
    goal = await _goal_row(session, row.goal_id)
    if not await may_change(session, principal, goal.employee_id):
        raise Forbidden(NOT_YOURS)
    check_version(expected_versions, row.version)
    fields = sorted(change.model_fields_set)
    values = {field: getattr(change, field) for field in fields}
    start = values.get("start_value", row.start_value)
    target = values.get("target_value", row.target_value)
    if start == target:
        raise ValidationFailed.for_field(
            "/body/target_value", "The target must differ from the start value."
        )
    before = _snapshot(row, fields)
    for field, value in values.items():
        setattr(row, field, value)
    old, new = audit.changed_fields(before, _snapshot(row, fields))
    if new:
        await session.flush()
        await audit.record(
            session,
            action="key_result.updated",
            entity_type="key_result",
            entity_id=row.id,
            before=old,
            after=new,
        )
    return key_result_of(row)


# Who may change what


async def may_change(session: AsyncSession, principal: Principal, employee_id: uuid.UUID) -> bool:
    """Return whether the caller may set and change `employee_id`'s goals.

    The owner, their managers up the line and HR may; admins only for themselves and the people
    below them, like anyone else.
    """
    return employee_id in await _editable(session, principal, [employee_id])


async def _editable(
    session: AsyncSession, principal: Principal, owners: Iterable[uuid.UUID]
) -> set[uuid.UUID]:
    """Return those of `owners` whose goals the caller may change."""
    wanted = set(owners)
    if principal.role is Role.HR:
        return wanted
    me = principal.employee_id
    mine = {me} if me in wanted and me is not None else set()
    return mine | await below(session, me, wanted - mine)


async def _goal_row(session: AsyncSession, goal_id: uuid.UUID) -> GoalRow:
    row = await session.get(GoalRow, goal_id)
    if row is None:
        raise NotFound(NO_SUCH_GOAL)
    return row


async def _check_cycle(session: AsyncSession, cycle_id: uuid.UUID) -> None:
    if await session.get(CycleRow, cycle_id) is None:
        raise ValidationFailed.for_field("/body/cycle_id", "There is no such review cycle.")


def _snapshot(row: GoalRow | KeyResultRow, fields: Iterable[str]) -> dict[str, Any]:
    return {field: getattr(row, field) for field in fields}
