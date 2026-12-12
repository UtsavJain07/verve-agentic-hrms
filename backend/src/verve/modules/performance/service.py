"""Review cycles and reviews.

HR creates one cycle per half year, activates it (every review of the cycle is created in that
transaction) and closes it. A review moves from the reviewee's self review to the reviewer's, and
the reviewer's completes it; HR completes it when there is no reviewer or the reviewer has left.
Reviews change only inside a `system` block, after this module has checked who may act, as leave
requests do. Every change is audited, and each submission tells the next person by an event.
"""

import uuid
from collections.abc import Sequence
from datetime import date
from typing import Any, Final

from sqlalchemy import ColumnElement, and_, insert, or_, select, true, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from verve.core.db import session_clock, session_ids
from verve.core.errors import Conflict, Forbidden, NotFound, ValidationFailed
from verve.core.etag import check_version
from verve.core.pagination import decode_cursor, key_text, key_uuid, page_of
from verve.core.rls import system_role
from verve.core.security import Principal, Role
from verve.modules.audit import service as audit
from verve.modules.events.models import Topic
from verve.modules.events.service import Aggregate, record_event
from verve.modules.org.cards import full_name, load_cards, sort_name
from verve.modules.org.models import Employee, EmployeeStatus
from verve.modules.org.schemas import EmployeeCard
from verve.modules.performance.models import CycleKind, CycleStatus, ReviewStatus
from verve.modules.performance.models import Review as ReviewRow
from verve.modules.performance.models import ReviewCycle as CycleRow
from verve.modules.performance.schemas import (
    ManagerReviewSubmit,
    Review,
    ReviewCycle,
    ReviewCycleCreate,
    ReviewCycleUpdate,
    ReviewScope,
    SelfReviewSubmit,
)
from verve.modules.performance.scope import subtree

REVIEWS_LISTING: Final = "reviews:name"
NO_SUCH_CYCLE: Final = "There is no such review cycle."
NO_SUCH_REVIEW: Final = "There is no such review."
# The first and the last day of each half of the year, as (month, day).
HALVES: Final = {CycleKind.H1: ((1, 1), (6, 30)), CycleKind.H2: ((7, 1), (12, 31))}
CYCLE_FIELDS: Final = ("name", "self_due", "manager_due")
# Who signs a review that HR completed when the person had no reviewer, in its event.
HR_NAME: Final = "HR"


class CycleState(Conflict):
    """The review cycle is not in a state that allows this (409)."""

    slug = "cycle-state"
    title = "Cycle state"


class ReviewState(Conflict):
    """The review is not in a state that allows this, such as a manager's review first (409)."""

    slug = "review-state"
    title = "Review state"


class NotYourReview(Forbidden):
    """Only the reviewee, the reviewer or (when there is none) HR may do this (403)."""

    slug = "not-your-review"
    title = "Not your review"


# Cycles


def half_of(kind: CycleKind, year: int) -> tuple[date, date]:
    """Return the first and the last day of a half year."""
    (first_month, first_day), (last_month, last_day) = HALVES[kind]
    return date(year, first_month, first_day), date(year, last_month, last_day)


def cycle_name(kind: CycleKind, year: int) -> str:
    """Return the usual name of a half year's cycle, such as `H1 2026`."""
    return f"{kind.value.upper()} {year}"


def cycle_of(row: CycleRow) -> ReviewCycle:
    """Return the API body of a review cycle."""
    return ReviewCycle(
        id=row.id,
        name=row.name,
        kind=row.kind,
        year=row.year,
        starts_on=row.starts_on,
        ends_on=row.ends_on,
        self_due=row.self_due,
        manager_due=row.manager_due,
        status=row.status,
        activated_at=row.activated_at,
        closed_at=row.closed_at,
        version=row.version,
    )


async def list_cycles(session: AsyncSession) -> list[ReviewCycle]:
    """Return every review cycle, newest half first."""
    rows = await session.scalars(
        select(CycleRow).order_by(CycleRow.year.desc(), CycleRow.kind.desc())
    )
    return [cycle_of(row) for row in rows]


async def create_cycle(session: AsyncSession, cycle: ReviewCycleCreate) -> ReviewCycle:
    """Create the review cycle of a half year as a draft.

    Raises:
        ValidationFailed: If self reviews are due before the half starts, or managers' reviews
            before self reviews.
        Conflict: If the half already has a cycle.
    """
    starts_on, ends_on = half_of(cycle.kind, cycle.year)
    _check_due_dates(starts_on, cycle.self_due, cycle.manager_due)
    usual_name = cycle_name(cycle.kind, cycle.year)
    taken = await session.scalar(
        select(CycleRow.name).where(CycleRow.year == cycle.year, CycleRow.kind == cycle.kind)
    )
    if taken is not None:
        raise Conflict(f"{usual_name} already has a review cycle, {taken}.")
    row = CycleRow(
        name=cycle.name or usual_name,
        kind=cycle.kind,
        year=cycle.year,
        starts_on=starts_on,
        ends_on=ends_on,
        self_due=cycle.self_due,
        manager_due=cycle.manager_due,
        status=CycleStatus.DRAFT,
        activated_at=None,
        closed_at=None,
    )
    session.add(row)
    await session.flush()
    await audit.record(
        session,
        action="review_cycle.created",
        entity_type="review_cycle",
        entity_id=row.id,
        after=_snapshot(row, ("kind", "year", *CYCLE_FIELDS, "status")),
    )
    return cycle_of(row)


async def update_cycle(
    session: AsyncSession,
    cycle_id: uuid.UUID,
    change: ReviewCycleUpdate,
    expected_versions: frozenset[int],
) -> ReviewCycle:
    """Rename a cycle, or change a draft's due dates; only the fields sent change.

    Raises:
        NotFound: If there is no such cycle.
        PreconditionFailed: If the cycle changed since the caller read it.
        CycleState: If the due dates change once the cycle is no longer a draft.
        ValidationFailed: If the new due dates are out of order.
    """
    row = await find_cycle(session, cycle_id)
    check_version(expected_versions, row.version)
    fields = sorted(change.model_fields_set)
    values = {field: getattr(change, field) for field in fields}
    self_due = values.get("self_due", row.self_due)
    manager_due = values.get("manager_due", row.manager_due)
    if (self_due, manager_due) != (row.self_due, row.manager_due):
        if row.status is not CycleStatus.DRAFT:
            raise CycleState("The due dates change only while the cycle is a draft.")
        _check_due_dates(row.starts_on, self_due, manager_due)
    before = _snapshot(row, fields)
    for field, value in values.items():
        setattr(row, field, value)
    old, new = audit.changed_fields(before, _snapshot(row, fields))
    if new:
        await session.flush()
        await audit.record(
            session,
            action="review_cycle.updated",
            entity_type="review_cycle",
            entity_id=row.id,
            before=old,
            after=new,
        )
    return cycle_of(row)


async def activate_cycle(session: AsyncSession, cycle_id: uuid.UUID) -> ReviewCycle:
    """Open a draft cycle: everyone active who joined by its last day gets a review.

    Each review's reviewer is the person's manager at this moment; HR reviews people without
    one. The reviews are created in the same transaction.

    Raises:
        NotFound: If there is no such cycle.
        CycleState: If the cycle is not a draft.
    """
    row = await find_cycle(session, cycle_id, lock=True)
    if row.status is not CycleStatus.DRAFT:
        raise CycleState(f"Only a draft cycle is activated; {row.name} is {row.status}.")
    people = (
        await session.execute(
            select(Employee.id, Employee.manager_id)
            .where(Employee.status == EmployeeStatus.ACTIVE, Employee.join_date <= row.ends_on)
            .order_by(Employee.id)
        )
    ).all()
    now = session_clock(session).now()
    ids = session_ids(session)
    reviews = [
        _new_review(ids.new(), row.id, employee_id, manager_id, now)
        for employee_id, manager_id in people
    ]
    if reviews:
        async with system_role(session):
            await session.execute(insert(ReviewRow), reviews)
    row.status = CycleStatus.ACTIVE
    row.activated_at = now
    await session.flush()
    await audit.record(
        session,
        action="review_cycle.activated",
        entity_type="review_cycle",
        entity_id=row.id,
        before={"status": CycleStatus.DRAFT},
        after={"status": row.status, "reviews": len(reviews)},
    )
    return cycle_of(row)


async def close_cycle(session: AsyncSession, cycle_id: uuid.UUID) -> ReviewCycle:
    """Close an active cycle: it takes no more reviews.

    Raises:
        NotFound: If there is no such cycle.
        CycleState: If the cycle is not active.
    """
    row = await find_cycle(session, cycle_id, lock=True)
    if row.status is not CycleStatus.ACTIVE:
        raise CycleState(f"Only an active cycle is closed; {row.name} is {row.status}.")
    row.status = CycleStatus.CLOSED
    row.closed_at = session_clock(session).now()
    await session.flush()
    await audit.record(
        session,
        action="review_cycle.closed",
        entity_type="review_cycle",
        entity_id=row.id,
        before={"status": CycleStatus.ACTIVE},
        after={"status": row.status},
    )
    return cycle_of(row)


def _check_due_dates(starts_on: date, self_due: date, manager_due: date) -> None:
    if self_due < starts_on:
        raise ValidationFailed.for_field(
            "/body/self_due",
            f"Self reviews are due on or after {starts_on.isoformat()}, the first day of the half.",
        )
    if manager_due < self_due:
        raise ValidationFailed.for_field(
            "/body/manager_due", "Managers' reviews are due on or after the self reviews."
        )


async def find_cycle(session: AsyncSession, cycle_id: uuid.UUID, *, lock: bool = False) -> CycleRow:
    """Return a review cycle, locked until the transaction ends when `lock` is set.

    Raises:
        NotFound: If there is no such cycle.
    """
    row = await session.get(CycleRow, cycle_id, with_for_update=lock)
    if row is None:
        raise NotFound(NO_SUCH_CYCLE)
    return row


def _new_review(
    review_id: uuid.UUID,
    cycle_id: uuid.UUID,
    employee_id: uuid.UUID,
    reviewer_id: uuid.UUID | None,
    now: Any,
) -> dict[str, Any]:
    return {
        "id": review_id,
        "cycle_id": cycle_id,
        "employee_id": employee_id,
        "reviewer_id": reviewer_id,
        "status": ReviewStatus.SELF_PENDING,
        "created_at": now,
        "updated_at": now,
        "version": 1,
    }


# Reviews


async def list_reviews(  # noqa: PLR0913 - the listing's filters and page
    session: AsyncSession,
    principal: Principal,
    cycle_id: uuid.UUID,
    *,
    scope: ReviewScope,
    cursor: str | None,
    limit: int,
) -> tuple[list[Review], str | None]:
    """Return one page of a cycle's reviews, by the reviewee's name.

    Row-level security decides which reviews the caller sees; the scope only narrows them.

    Args:
        session: The caller's session.
        principal: The caller.
        cycle_id: The cycle.
        scope: `mine` (the caller's own), `to_write` (manager's reviews the caller may submit
            now), `team` (the caller's reporting subtree) or `all`.
        cursor: Where the previous page ended.
        limit: The page size.

    Returns:
        The reviews of the page, and the cursor of the next page or `None`.

    Raises:
        NotFound: If there is no such cycle.
    """
    cycle = await find_cycle(session, cycle_id)
    condition = _in_scope(principal, scope)
    if condition is None:
        return [], None
    name = sort_name()
    query = (
        select(ReviewRow, name)
        .join(Employee, Employee.id == ReviewRow.employee_id)
        .where(ReviewRow.cycle_id == cycle.id, condition)
    )
    if cursor is not None:
        after_name, after_id = decode_cursor(cursor, REVIEWS_LISTING, (key_text, key_uuid))
        query = query.where(tuple_(name, ReviewRow.id) > tuple_(after_name, after_id))
    rows = (await session.execute(query.order_by(name, ReviewRow.id).limit(limit + 1))).all()
    page, next_cursor = page_of(rows, limit, REVIEWS_LISTING, lambda row: (row[1], str(row[0].id)))
    return await to_reviews(session, principal, [row[0] for row in page]), next_cursor


def _in_scope(principal: Principal, scope: ReviewScope) -> ColumnElement[bool] | None:
    """Return the condition of a scope of reviews, or `None` when the scope holds none."""
    me = principal.employee_id
    if scope == "all":
        return true()
    if scope == "to_write":
        return _to_write(principal)
    if me is None:
        return None
    if scope == "mine":
        return ReviewRow.employee_id == me
    return ReviewRow.employee_id.in_(subtree(me))


def _to_write(principal: Principal) -> ColumnElement[bool] | None:
    """Return the condition "the caller may submit the manager's review now", as `may_complete`."""
    me = principal.employee_id
    writers: list[ColumnElement[bool]] = [] if me is None else [ReviewRow.reviewer_id == me]
    if principal.role is Role.HR:
        reviewer = aliased(Employee, name="reviewer")
        left = select(reviewer.id).where(
            reviewer.id == ReviewRow.reviewer_id, reviewer.status == EmployeeStatus.EXITED
        )
        writers += [ReviewRow.reviewer_id.is_(None), left.exists()]
    if not writers:
        return None
    return and_(
        ReviewRow.status == ReviewStatus.MANAGER_PENDING,
        ReviewRow.employee_id.is_distinct_from(me),
        or_(*writers),
    )


async def get_review(session: AsyncSession, principal: Principal, review_id: uuid.UUID) -> Review:
    """Return one review the caller may see.

    Raises:
        NotFound: If there is no such review, or the caller may not see it.
    """
    row = await session.get(ReviewRow, review_id)
    if row is None:
        raise NotFound(NO_SUCH_REVIEW)
    return (await to_reviews(session, principal, [row]))[0]


async def submit_self_review(
    session: AsyncSession, principal: Principal, review_id: uuid.UUID, body: SelfReviewSubmit
) -> Review:
    """Submit the reviewee's own assessment; the reviewer (or HR) hears of it.

    Raises:
        NotFound: If there is no such review, or the caller may not see it.
        NotYourReview: If the caller is not the person reviewed.
        CycleState: If the cycle is closed.
        ReviewState: If the self review was already submitted.
    """
    review = await _locked_review(session, review_id)
    if review.employee_id != principal.employee_id:
        raise NotYourReview("Only the person reviewed submits the self review.")
    cycle = await _open_cycle(session, review.cycle_id)
    if review.status is not ReviewStatus.SELF_PENDING:
        raise ReviewState("The self review was already submitted.")
    async with system_role(session):
        review.self_rating = body.rating
        review.self_text = body.text
        review.self_submitted_at = session_clock(session).now()
        review.status = ReviewStatus.MANAGER_PENDING
    await audit.record(
        session,
        action="review.self_submitted",
        entity_type="review",
        entity_id=review.id,
        before={"status": ReviewStatus.SELF_PENDING},
        after={"status": review.status, "self_rating": review.self_rating},
    )
    employee = await session.get(Employee, review.employee_id)
    await record_event(
        session,
        Topic.REVIEW_SELF_SUBMITTED,
        Aggregate("review", review.id),
        _payload(review, cycle, employee)
        | {"reviewer_id": review.reviewer_id, "manager_due": cycle.manager_due},
    )
    return (await to_reviews(session, principal, [review]))[0]


async def submit_manager_review(
    session: AsyncSession, principal: Principal, review_id: uuid.UUID, body: ManagerReviewSubmit
) -> Review:
    """Submit the reviewer's assessment, which completes the review; the reviewee hears of it.

    Raises:
        NotFound: If there is no such review, or the caller may not see it.
        NotYourReview: If the caller is not the reviewer, nor HR for a review without one.
        CycleState: If the cycle is closed.
        ReviewState: If the self review is still to come, or the review is complete.
    """
    review = await _locked_review(session, review_id)
    reviewer = (
        None
        if review.reviewer_id is None
        else (await load_cards(session, [review.reviewer_id])).get(review.reviewer_id)
    )
    if not may_complete(principal, review, reviewer):
        raise NotYourReview(
            "Only the reviewer completes this review, or HR when there is no reviewer or the "
            "reviewer has left."
        )
    cycle = await _open_cycle(session, review.cycle_id)
    if review.status is ReviewStatus.SELF_PENDING:
        raise ReviewState("The self review comes first.")
    if review.status is ReviewStatus.COMPLETED:
        raise ReviewState("The review is already completed.")
    async with system_role(session):
        review.manager_rating = body.rating
        review.manager_text = body.text
        review.manager_submitted_at = session_clock(session).now()
        review.completed_by = principal.user_id
        review.status = ReviewStatus.COMPLETED
    await audit.record(
        session,
        action="review.completed",
        entity_type="review",
        entity_id=review.id,
        before={"status": ReviewStatus.MANAGER_PENDING},
        after={"status": review.status, "manager_rating": review.manager_rating},
    )
    employee = await session.get(Employee, review.employee_id)
    signer = None
    if principal.employee_id is not None:
        signer = await session.get(Employee, principal.employee_id)
    signed = HR_NAME if signer is None else full_name(signer.first_name, signer.last_name)
    await record_event(
        session,
        Topic.REVIEW_COMPLETED,
        Aggregate("review", review.id),
        _payload(review, cycle, employee) | {"completed_by_name": signed},
    )
    return (await to_reviews(session, principal, [review]))[0]


async def to_reviews(
    session: AsyncSession, principal: Principal, rows: Sequence[ReviewRow]
) -> list[Review]:
    """Return the response bodies of reviews, with their people and what the caller may do."""
    if not rows:
        return []
    people = {row.employee_id for row in rows}
    people |= {row.reviewer_id for row in rows if row.reviewer_id is not None}
    cards = await load_cards(session, people)
    cycles = {
        cycle.id: cycle
        for cycle in await session.scalars(
            select(CycleRow).where(CycleRow.id.in_({row.cycle_id for row in rows}))
        )
    }
    return [_review_of(row, principal, cards, cycles[row.cycle_id]) for row in rows]


def may_complete(principal: Principal, review: ReviewRow, reviewer: EmployeeCard | None) -> bool:
    """Return whether the caller may submit the manager's review of `review`.

    The reviewer may; HR may when the person has no reviewer or the reviewer has left. Nobody
    completes their own review.

    Args:
        principal: The caller.
        review: The review.
        reviewer: The reviewer's card, or `None` when the review has no reviewer.
    """
    if review.employee_id == principal.employee_id:
        return False
    if review.reviewer_id is not None and review.reviewer_id == principal.employee_id:
        return True
    gone = reviewer is None or reviewer.status is EmployeeStatus.EXITED
    return principal.role is Role.HR and gone


def _review_of(
    row: ReviewRow,
    principal: Principal,
    cards: dict[uuid.UUID, EmployeeCard],
    cycle: CycleRow,
) -> Review:
    reviewer = None if row.reviewer_id is None else cards.get(row.reviewer_id)
    is_open = cycle.status is CycleStatus.ACTIVE
    return Review(
        id=row.id,
        cycle_id=row.cycle_id,
        employee=cards[row.employee_id],
        reviewer=reviewer,
        status=row.status,
        self_rating=row.self_rating,
        self_text=row.self_text,
        self_submitted_at=row.self_submitted_at,
        manager_rating=row.manager_rating,
        manager_text=row.manager_text,
        manager_submitted_at=row.manager_submitted_at,
        can_submit_self=is_open
        and row.status is ReviewStatus.SELF_PENDING
        and row.employee_id == principal.employee_id,
        can_submit_manager=is_open
        and row.status is ReviewStatus.MANAGER_PENDING
        and may_complete(principal, row, reviewer),
        version=row.version,
    )


async def _locked_review(session: AsyncSession, review_id: uuid.UUID) -> ReviewRow:
    """Return a review the caller may see, locked and read again until the transaction ends."""
    review = await session.get(ReviewRow, review_id)
    if review is None:
        raise NotFound(NO_SUCH_REVIEW)
    # Only the system may change reviews, and locking a row asks for that right.
    async with system_role(session):
        await session.refresh(review, with_for_update=True)
    return review


async def _open_cycle(session: AsyncSession, cycle_id: uuid.UUID) -> CycleRow:
    cycle = await find_cycle(session, cycle_id)
    if cycle.status is not CycleStatus.ACTIVE:
        raise CycleState(f"{cycle.name} is {cycle.status}: it takes no reviews.")
    return cycle


def _payload(review: ReviewRow, cycle: CycleRow, employee: Employee | None) -> dict[str, Any]:
    """Return what every event about a review carries for its messages."""
    return {
        "review_id": review.id,
        "cycle_id": cycle.id,
        "cycle_name": cycle.name,
        "employee_id": review.employee_id,
        "employee_name": None
        if employee is None
        else full_name(employee.first_name, employee.last_name),
    }


def _snapshot(row: CycleRow, fields: Sequence[str]) -> dict[str, Any]:
    return {field: getattr(row, field) for field in fields}
