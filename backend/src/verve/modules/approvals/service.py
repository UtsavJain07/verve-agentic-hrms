"""The approvals inbox: listing, reading with the impact brief, deciding and reminding.

A decision locks things in one order everywhere: the requester's leave balance (for leave),
then the approval, then the request. Cancelling a request takes the same locks in the same
order, so an employee cancelling while their manager approves never deadlocks: one waits, then
sees the other's result (`approval-decided`, or a request that is no longer pending).
"""

import uuid
from collections.abc import Sequence
from datetime import datetime, timedelta
from http import HTTPStatus
from typing import Any, Final

from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verve.core.clock import COMPANY_TZ
from verve.core.context import RequestContext
from verve.core.db import session_clock, transaction
from verve.core.errors import (
    PROBLEM_TYPE_PREFIX,
    Conflict,
    DomainError,
    Forbidden,
    NotFound,
    database_problem,
)
from verve.core.etag import check_version
from verve.core.pagination import decode_cursor, key_uuid, page_of
from verve.core.rls import system_role
from verve.core.security import Principal, Role
from verve.modules.approvals.impact import impact_brief
from verve.modules.approvals.models import Approval as ApprovalRow
from verve.modules.approvals.models import ApprovalStatus, ApproverRule, Decision, SubjectType
from verve.modules.approvals.schemas import (
    Approval,
    ApprovalDetail,
    BulkDecisionRequest,
    BulkDecisionResult,
    BulkItemResult,
    DecisionRequest,
    LeaveSubject,
    RegularisationSubject,
)
from verve.modules.audit import service as audit
from verve.modules.events.models import Topic
from verve.modules.events.service import Aggregate, record_event
from verve.modules.leave.models import LeaveRequest, LeaveType
from verve.modules.leave.requests import settle_leave
from verve.modules.leave.service import lock_balance
from verve.modules.org.cards import full_name, load_cards
from verve.modules.org.models import Employee
from verve.modules.time.models import Regularisation, WorkMode
from verve.modules.time.service import settle_regularisation

# Reminders start a day before a decision is due, and go out at most once a day.
REMIND_BEFORE: Final = timedelta(hours=24)
DECIDED_TOPIC: Final = {
    SubjectType.LEAVE_REQUEST: Topic.LEAVE_DECIDED,
    SubjectType.REGULARISATION: Topic.REGULARISATION_DECIDED,
}


class ApprovalNotYours(Forbidden):
    """The caller may not decide this approval (403)."""

    slug = "approval-not-yours"
    title = "Not your approval"


class ApprovalDecided(Conflict):
    """The approval was already decided, cancelled or expired (409)."""

    slug = "approval-decided"
    title = "Approval already decided"


# Reading


async def list_approvals(  # noqa: PLR0913 - the listing's filters and page
    session: AsyncSession,
    principal: Principal,
    *,
    status: ApprovalStatus | None,
    mine: bool,
    cursor: str | None,
    limit: int,
) -> tuple[list[Approval], str | None]:
    """Return approvals the caller may see; oldest first while pending, else newest first.

    Args:
        session: The caller's session; row-level security shows them the approvals they asked
            for or decide, and HR and admins every approval.
        principal: The caller.
        status: Only approvals in this state.
        mine: Only those waiting for the caller's own decision: named to them, or (for HR)
            left to HR as a group.
        cursor: The cursor of the previous page.
        limit: The page size.

    Returns:
        The page and the cursor of the next one.
    """
    query = select(ApprovalRow)
    if mine:
        query = query.where(_waiting_for(principal))
    if status is not None:
        query = query.where(ApprovalRow.status == status)
    # Pending approvals come oldest first, which is also by due date; history newest first.
    oldest_first = status is ApprovalStatus.PENDING
    listing = "approvals:oldest" if oldest_first else "approvals:newest"
    if cursor is not None:
        (after,) = decode_cursor(cursor, listing, (key_uuid,))
        query = query.where(ApprovalRow.id > after if oldest_first else ApprovalRow.id < after)
    order = ApprovalRow.id.asc() if oldest_first else ApprovalRow.id.desc()
    rows = (await session.scalars(query.order_by(order).limit(limit + 1))).all()
    page, next_cursor = page_of(rows, limit, listing, lambda row: (str(row.id),))
    return await to_approvals(session, page), next_cursor


def _waiting_for(principal: Principal) -> Any:
    """The condition "this approval waits for the caller's decision"."""
    named = ApprovalRow.approver_id == principal.employee_id
    if principal.role is not Role.HR:
        return named
    left_to_hr = and_(
        ApprovalRow.approver_rule == ApproverRule.HR,
        ApprovalRow.requested_by.is_distinct_from(principal.employee_id),
    )
    return or_(named, left_to_hr)


async def get_approval(
    session: AsyncSession, principal: Principal, approval_id: uuid.UUID
) -> ApprovalDetail:
    """Return one approval with its impact brief.

    The brief is shown to whoever may decide; the requester sees the approval without it.

    Raises:
        NotFound: If there is no such approval, or the caller may not see it.
    """
    row = await _visible(session, approval_id)
    (approval,) = await to_approvals(session, [row])
    detail = ApprovalDetail(**approval.model_dump())
    if row.subject_type is SubjectType.LEAVE_REQUEST and _may_decide(principal, row):
        request = await session.get(LeaveRequest, row.subject_id)
        if request is not None:
            detail.impact = await impact_brief(session, request)
    return detail


async def _visible(session: AsyncSession, approval_id: uuid.UUID) -> ApprovalRow:
    row = await session.get(ApprovalRow, approval_id)
    if row is None:
        raise NotFound("There is no such approval.")
    return row


def _may_decide(principal: Principal, approval: ApprovalRow) -> bool:
    """Whether the caller may decide: the named approver, or HR and admins; never the requester."""
    if approval.requested_by == principal.employee_id:
        return False
    return approval.approver_id == principal.employee_id or principal.role in (Role.HR, Role.ADMIN)


async def to_approvals(session: AsyncSession, rows: Sequence[ApprovalRow]) -> list[Approval]:
    """Return the response bodies of approvals, with their people and subjects."""
    people = {row.requested_by for row in rows} | {
        row.approver_id for row in rows if row.approver_id
    }
    cards = await load_cards(session, people)
    leaves = await _leave_subjects(
        session, [row.subject_id for row in rows if row.subject_type is SubjectType.LEAVE_REQUEST]
    )
    corrections = await _regularisation_subjects(
        session, [row.subject_id for row in rows if row.subject_type is SubjectType.REGULARISATION]
    )
    return [
        Approval(
            id=row.id,
            subject_type=row.subject_type,
            subject_id=row.subject_id,
            kind=row.kind,
            requested_by=cards[row.requested_by],
            approver_rule=row.approver_rule,
            approver=cards.get(row.approver_id) if row.approver_id else None,
            status=row.status,
            decision_note=row.decision_note,
            decided_by=row.decided_by,
            decided_at=row.decided_at,
            due_at=row.due_at,
            created_at=row.created_at,
            leave=leaves.get(row.subject_id),
            regularisation=corrections.get(row.subject_id),
            version=row.version,
        )
        for row in rows
    ]


async def _leave_subjects(
    session: AsyncSession, ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, LeaveSubject]:
    if not ids:
        return {}
    rows = await session.execute(
        select(LeaveRequest, LeaveType.code, LeaveType.name)
        .join(LeaveType, LeaveType.id == LeaveRequest.leave_type_id)
        .where(LeaveRequest.id.in_(ids))
    )
    return {
        request.id: LeaveSubject(
            code=request.code,
            leave_type_code=code,
            leave_type_name=name,
            start_date=request.start_date,
            end_date=request.end_date,
            start_half=request.start_half,
            end_half=request.end_half,
            days=request.days,
            reason=request.reason,
        )
        for request, code, name in rows
    }


async def _regularisation_subjects(
    session: AsyncSession, ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, RegularisationSubject]:
    if not ids:
        return {}
    rows = await session.scalars(select(Regularisation).where(Regularisation.id.in_(ids)))
    return {
        row.id: RegularisationSubject(
            work_date=row.work_date,
            check_in=row.requested["check_in"],
            check_out=row.requested["check_out"],
            mode=WorkMode(row.requested["mode"]),
            reason=row.reason,
        )
        for row in rows
    }


# Deciding


async def decide(
    session: AsyncSession,
    principal: Principal,
    approval_id: uuid.UUID,
    body: DecisionRequest,
    expected_versions: frozenset[int],
) -> Approval:
    """Approve or reject a request, and apply the decision to it.

    Raises:
        NotFound: If the caller may not see the approval.
        ApprovalNotYours: If it is the caller's own request, or waits for someone else.
        ApprovalDecided: If it was already decided, cancelled or expired.
        PreconditionFailed: If it changed since the caller read it.
        InsufficientBalance: If the balance no longer covers approved leave.
    """
    approval = await _visible(session, approval_id)
    if not _may_decide(principal, approval):
        detail = (
            "Nobody decides their own request."
            if approval.requested_by == principal.employee_id
            else "This approval waits for someone else's decision."
        )
        raise ApprovalNotYours(detail)
    if approval.subject_type is SubjectType.LEAVE_REQUEST:
        await lock_balance(session, approval.requested_by)
    async with system_role(session):
        await session.refresh(approval, with_for_update=True)
    if approval.status is not ApprovalStatus.PENDING:
        raise ApprovalDecided(f"This approval is already {approval.status}.")
    check_version(expected_versions, approval.version)
    approved = body.decision is Decision.APPROVE
    payload = await _settle(session, approval, approved=approved, note=body.note)
    async with system_role(session):
        approval.status = ApprovalStatus.APPROVED if approved else ApprovalStatus.REJECTED
        approval.decision_note = body.note
        approval.decided_by = principal.user_id
        approval.decided_at = session_clock(session).now()
    await audit.record(
        session,
        action="approval.decided",
        entity_type="approval",
        entity_id=approval.id,
        before={"status": ApprovalStatus.PENDING},
        after={"status": approval.status, "note": body.note},
    )
    await record_event(
        session,
        DECIDED_TOPIC[approval.subject_type],
        Aggregate(approval.subject_type, approval.subject_id),
        payload | {"approval_id": approval.id},
    )
    return (await to_approvals(session, [approval]))[0]


async def _settle(
    session: AsyncSession, approval: ApprovalRow, *, approved: bool, note: str | None
) -> dict[str, Any]:
    if approval.subject_type is SubjectType.LEAVE_REQUEST:
        return await settle_leave(session, approval.subject_id, approved=approved, note=note)
    return await settle_regularisation(session, approval.subject_id, approved=approved, note=note)


async def decide_many(
    sessions: async_sessionmaker[AsyncSession],
    context: RequestContext,
    principal: Principal,
    body: BulkDecisionRequest,
) -> BulkDecisionResult:
    """Take the same decision on several approvals, each in its own transaction.

    One failure (someone else decided first, a stale version) does not undo the others; the
    result lists what happened to each, in the order given.
    """
    results = []
    decision = DecisionRequest(decision=body.decision, note=body.note)
    for item in body.items:
        try:
            async with transaction(sessions, context) as session:
                approval = await decide(
                    session, principal, item.id, decision, frozenset({item.version})
                )
        except Exception as exc:  # noqa: BLE001 - each failure becomes that item's result
            results.append(_failure(item.id, exc))
            continue
        results.append(BulkItemResult(id=item.id, status=HTTPStatus.OK, approval=approval))
    failed = sum(1 for result in results if result.approval is None)
    return BulkDecisionResult(results=results, succeeded=len(results) - failed, failed=failed)


def _failure(approval_id: uuid.UUID, exc: Exception) -> BulkItemResult:
    """Return an item's result for a failure that is the client's to handle, or re-raise."""
    problem = database_problem(exc) or (exc if isinstance(exc, DomainError) else None)
    if problem is None:
        raise exc
    return BulkItemResult(
        id=approval_id,
        status=problem.status,
        problem_type=PROBLEM_TYPE_PREFIX + problem.slug,
        detail=problem.detail,
    )


# Reminders


async def remind_approvals(session: AsyncSession, now: datetime) -> int:
    """Remind approvers of decisions due within a day or overdue, once per approval per day.

    Args:
        session: A session in a `system` context.
        now: The job's time, from the Clock.

    Returns:
        How many reminders were recorded.
    """
    today = now.astimezone(COMPANY_TZ).date()
    # Bookkeeping, not a change of the approval: a plain UPDATE keeps its version, so an approver
    # holding it can still decide. The condition makes a second run the same day (or a second
    # worker) find nothing to remind.
    rows = (
        await session.execute(
            update(ApprovalRow)
            .where(
                ApprovalRow.status == ApprovalStatus.PENDING,
                ApprovalRow.due_at <= now + REMIND_BEFORE,
                or_(ApprovalRow.reminded_on.is_(None), ApprovalRow.reminded_on < today),
            )
            .values(reminded_on=today)
            .returning(
                ApprovalRow.id,
                ApprovalRow.requested_by,
                ApprovalRow.approver_id,
                ApprovalRow.due_at,
                ApprovalRow.subject_type,
            ),
            execution_options={"synchronize_session": False},
        )
    ).all()
    names = await _names(session, {row[1] for row in rows})
    for approval_id, requested_by, approver_id, due_at, subject_type in sorted(rows):
        await record_event(
            session,
            Topic.APPROVAL_REMINDER,
            Aggregate("approval", approval_id),
            {
                "approval_id": approval_id,
                "subject_type": subject_type,
                "employee_id": requested_by,
                "employee_name": names.get(requested_by, ""),
                "approver_id": approver_id,
                "due_on": due_at.astimezone(COMPANY_TZ).date(),
            },
        )
    return len(rows)


async def _names(session: AsyncSession, ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not ids:
        return {}
    rows = await session.execute(
        select(Employee.id, Employee.first_name, Employee.last_name).where(Employee.id.in_(ids))
    )
    return {person: full_name(first, last) for person, first, last in rows}
