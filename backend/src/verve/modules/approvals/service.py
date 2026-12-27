"""The approvals inbox: listing, reading with the impact brief, deciding and reminding.

A decision locks things in one order everywhere: the requester's leave balance (for leave) or
the payroll run (for a run), then the approval, then the request. Cancelling a request takes the
same locks in the same order, so an employee cancelling while their manager approves never
deadlocks: one waits, then sees the other's result (`approval-decided`, or a request that is no
longer pending).

Who decides depends on the subject. Leave and attendance corrections: the named approver, or HR
and admins. Payroll runs: HR, but never whoever computed or submitted the run (four eyes).
Bank-account changes, job openings (requisitions) and screening rubrics: HR. Admins decide none
of these, and nobody decides their own request, except a change proposed for them: its asker
alone confirms it. An action the assistant proposed locks the run first, then the approval, then
the action; a change an MCP client proposed locks the change, then the approval. A change that
expired is closed with its approval instead of being decided, and the API answers that it
expired once that is committed.
"""

import uuid
from collections.abc import Sequence
from datetime import datetime, timedelta
from http import HTTPStatus
from typing import Any, Final

from sqlalchemy import and_, column, exists, or_, select, table, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verve.ai.copilot.models import AgentActionRow, AgentRunRow
from verve.core.clock import COMPANY_TZ
from verve.core.context import RequestContext
from verve.core.db import session_clock, transaction
from verve.core.errors import (
    PROBLEM_TYPE_PREFIX,
    DomainError,
    Forbidden,
    NotFound,
    database_problem,
)
from verve.core.etag import check_version
from verve.core.pagination import decode_cursor, key_uuid, page_of
from verve.core.rls import system_role
from verve.core.security import Principal, Role
from verve.modules.approvals.agent_actions import (
    AgentActionChecks,
    lock_run_of,
    settle_agent_action,
)
from verve.modules.approvals.errors import ApprovalDecided, ApprovalNotYours
from verve.modules.approvals.impact import impact_brief
from verve.modules.approvals.mcp_actions import (
    EXPIRED_KEY,
    McpActionExecutor,
    McpActionRow,
    lock_mcp_action,
    settle_mcp_action,
)
from verve.modules.approvals.models import Approval as ApprovalRow
from verve.modules.approvals.models import (
    ApprovalKind,
    ApprovalStatus,
    ApproverRule,
    Decision,
    SubjectType,
)
from verve.modules.approvals.schemas import (
    AgentActionPreview,
    AgentActionSubject,
    Approval,
    ApprovalDetail,
    BankChangeSubject,
    BulkDecisionRequest,
    BulkDecisionResult,
    BulkItemResult,
    DecisionRequest,
    LeaveSubject,
    McpActionSubject,
    PayrollRunSubject,
    RegularisationSubject,
)
from verve.modules.audit import service as audit
from verve.modules.events.models import Topic
from verve.modules.events.service import Aggregate, record_event
from verve.modules.identity.models import PersonalAccessToken
from verve.modules.leave.models import LeaveRequest, LeaveType
from verve.modules.leave.requests import settle_leave
from verve.modules.leave.service import lock_balance
from verve.modules.org.cards import full_name, load_cards
from verve.modules.org.models import Employee
from verve.modules.payroll.bank import settle_bank_change
from verve.modules.payroll.counts import NO_ANOMALIES, open_anomaly_counts, people_counts
from verve.modules.payroll.errors import FourEyes
from verve.modules.payroll.finalize import (
    FOUR_EYES,
    lock_run,
    may_finalize,
    settle_payroll_run,
)
from verve.modules.payroll.models import BankChangeRequest, PayrollRun
from verve.modules.payroll.rules import RulesBook
from verve.modules.payroll.users import ref_of, user_refs
from verve.modules.recruiting.approval import (
    requisition_subjects,
    rubric_subjects,
    settle_requisition,
    settle_rubric,
)
from verve.modules.time.models import Regularisation, WorkMode
from verve.modules.time.service import settle_regularisation

# Reminders start a day before a decision is due, and go out at most once a day.
REMIND_BEFORE: Final = timedelta(hours=24)
DECIDED_TOPIC: Final = {
    SubjectType.LEAVE_REQUEST: Topic.LEAVE_DECIDED,
    SubjectType.REGULARISATION: Topic.REGULARISATION_DECIDED,
    SubjectType.PAYROLL_RUN: Topic.PAYROLL_DECIDED,
    SubjectType.BANK_CHANGE: Topic.BANK_CHANGE_DECIDED,
    SubjectType.REQUISITION: Topic.REQUISITION_DECIDED,
}
# The proposals a person confirms for themselves; nobody else decides them.
PROPOSALS: Final = (SubjectType.AGENT_ACTION, SubjectType.MCP_ACTION)
# Where a client's name is read for a change it proposed: its first call's activity row.
MCP_CALLS: Final = table("mcp_calls", column("id"), column("client_name"), schema="ai")
EXPIRED_CHANGE: Final = "This change expired: nothing older than 15 minutes is carried out."
# Subjects only HR decides, as a group; admins decide none of them.
HR_SUBJECTS: Final = (
    SubjectType.PAYROLL_RUN,
    SubjectType.BANK_CHANGE,
    SubjectType.REQUISITION,
    SubjectType.RUBRIC,
)

__all__ = ["ApprovalDecided", "ApprovalNotYours"]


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
        ~_prepared_by(principal.user_id),
    )
    return or_(named, left_to_hr)


def _prepared_by(user_id: uuid.UUID) -> Any:
    """The condition "this approval finalizes a run the user computed or submitted"."""
    return and_(
        ApprovalRow.subject_type == SubjectType.PAYROLL_RUN,
        exists().where(
            PayrollRun.id == ApprovalRow.subject_id,
            or_(PayrollRun.computed_by == user_id, PayrollRun.submitted_by == user_id),
        ),
    )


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
    if row.subject_type is SubjectType.LEAVE_REQUEST and await may_decide(session, principal, row):
        request = await session.get(LeaveRequest, row.subject_id)
        if request is not None:
            detail.impact = await impact_brief(session, request)
    return detail


async def _visible(session: AsyncSession, approval_id: uuid.UUID) -> ApprovalRow:
    row = await session.get(ApprovalRow, approval_id)
    if row is None:
        raise NotFound("There is no such approval.")
    return row


async def may_decide(session: AsyncSession, principal: Principal, approval: ApprovalRow) -> bool:
    """Whether the caller may decide an approval; never their own request, but one exception.

    Leave and attendance corrections: the named approver, or HR and admins. A payroll run: HR
    who neither computed nor submitted it. A bank-account change, a job opening or a screening
    rubric: HR. A change proposed for a person, by the assistant or an MCP client: that person,
    and nobody else (the one request a person decides).
    """
    match approval.subject_type:
        case SubjectType.AGENT_ACTION | SubjectType.MCP_ACTION:
            return approval.requested_by == principal.employee_id
        case _ if approval.requested_by == principal.employee_id:
            return False
        case SubjectType.PAYROLL_RUN:
            # Only HR sees a run in review, so for anyone else there is nothing to decide.
            run = await session.get(PayrollRun, approval.subject_id)
            return run is not None and may_finalize(principal, run)
        case SubjectType.BANK_CHANGE | SubjectType.REQUISITION | SubjectType.RUBRIC:
            return principal.role is Role.HR
        case SubjectType.LEAVE_REQUEST | SubjectType.REGULARISATION:
            return approval.approver_id == principal.employee_id or principal.role in (
                Role.HR,
                Role.ADMIN,
            )


def _refusal(principal: Principal, approval: ApprovalRow) -> Forbidden:
    """Return the problem that says why the caller may not decide an approval."""
    if approval.subject_type in PROPOSALS:
        return ApprovalNotYours("Only the person it was proposed for decides a proposed change.")
    if approval.subject_type in HR_SUBJECTS and principal.role is not Role.HR:
        return ApprovalNotYours(
            "Only HR decides payroll runs, bank-account changes, job openings and screening "
            "rubrics."
        )
    # A run's approval is asked for by its submitter, who is one of the four eyes.
    if approval.subject_type is SubjectType.PAYROLL_RUN:
        return FourEyes(FOUR_EYES)
    if approval.requested_by == principal.employee_id:
        return ApprovalNotYours("Nobody decides their own request.")
    return ApprovalNotYours("This approval waits for someone else's decision.")


async def to_approvals(session: AsyncSession, rows: Sequence[ApprovalRow]) -> list[Approval]:
    """Return the response bodies of approvals, with their people and subjects."""
    people = {row.requested_by for row in rows} | {
        row.approver_id for row in rows if row.approver_id
    }
    cards = await load_cards(session, people)
    leaves = await _leave_subjects(session, _subjects_of(rows, SubjectType.LEAVE_REQUEST))
    corrections = await _regularisation_subjects(
        session, _subjects_of(rows, SubjectType.REGULARISATION)
    )
    runs = await _payroll_subjects(session, _subjects_of(rows, SubjectType.PAYROLL_RUN))
    changes = await _bank_subjects(session, _subjects_of(rows, SubjectType.BANK_CHANGE))
    openings = await requisition_subjects(session, _subjects_of(rows, SubjectType.REQUISITION))
    rubrics = await rubric_subjects(session, _subjects_of(rows, SubjectType.RUBRIC))
    proposals = await _agent_action_subjects(session, rows)
    changes_over_mcp = await _mcp_action_subjects(session, rows)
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
            payroll_run=runs.get(row.subject_id),
            bank_change=changes.get(row.subject_id),
            requisition=openings.get(row.subject_id),
            rubric=rubrics.get(row.subject_id),
            agent_action=proposals.get(row.id),
            mcp_action=changes_over_mcp.get(row.id),
            version=row.version,
        )
        for row in rows
    ]


def _subjects_of(rows: Sequence[ApprovalRow], subject_type: SubjectType) -> list[uuid.UUID]:
    return [row.subject_id for row in rows if row.subject_type is subject_type]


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


async def _payroll_subjects(
    session: AsyncSession, ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, PayrollRunSubject]:
    """The runs approvals finalize, without pay figures.

    Admins list approvals but may not read a run in review, so the subjects are read as the
    system: only the period, state, counts and who prepared the run.
    """
    if not ids:
        return {}
    async with system_role(session):
        rows = (await session.scalars(select(PayrollRun).where(PayrollRun.id.in_(ids)))).all()
        people = await people_counts(session, ids)
        anomalies = await open_anomaly_counts(session, ids)
    refs = await user_refs(session, [user for row in rows for user in _preparers(row)])
    return {
        row.id: PayrollRunSubject(
            period=row.period,
            fy=row.fy,
            status=row.status,
            people=people.get(row.id, 0),
            open_anomalies=anomalies.get(row.id, NO_ANOMALIES),
            computed_by=ref_of(refs, row.computed_by),
            submitted_by=ref_of(refs, row.submitted_by),
        )
        for row in rows
    }


def _preparers(run: PayrollRun) -> tuple[uuid.UUID | None, uuid.UUID | None]:
    return run.computed_by, run.submitted_by


async def _agent_action_subjects(
    session: AsyncSession, rows: Sequence[ApprovalRow]
) -> dict[uuid.UUID, AgentActionSubject]:
    """The proposed actions approvals confirm, by approval; due when the proposal expires.

    A conversation deleted with its runs takes their actions along, and leaves their approvals
    without a subject: those have none here.
    """
    approvals = {
        row.subject_id: row for row in rows if row.subject_type is SubjectType.AGENT_ACTION
    }
    if not approvals:
        return {}
    found = await session.execute(
        select(AgentActionRow, AgentRunRow.thread_id)
        .join(AgentRunRow, AgentRunRow.id == AgentActionRow.run_id)
        .where(AgentActionRow.id.in_(approvals))
    )
    return {
        approvals[action.id].id: AgentActionSubject.model_validate(
            {
                "tool": action.tool,
                "summary": action.summary,
                "preview": AgentActionPreview.model_validate(action.preview),
                "preview_sha256": action.preview_sha256,
                "risk": action.risk,
                "run_id": action.run_id,
                "thread_id": thread_id,
                "expires_at": approvals[action.id].due_at,
            }
        )
        for action, thread_id in found
    }


async def _mcp_action_subjects(
    session: AsyncSession, rows: Sequence[ApprovalRow]
) -> dict[uuid.UUID, McpActionSubject]:
    """The changes MCP clients proposed that approvals confirm, by approval.

    Read as the system, as the assistant's cards are: the token's name and the client's name
    come from rows only the person (and the system) may read.
    """
    approvals = {row.subject_id: row for row in rows if row.subject_type is SubjectType.MCP_ACTION}
    if not approvals:
        return {}
    query = (
        select(McpActionRow, PersonalAccessToken.name, MCP_CALLS.c.client_name)
        .join(PersonalAccessToken, PersonalAccessToken.id == McpActionRow.token_id)
        .outerjoin(MCP_CALLS, MCP_CALLS.c.id == McpActionRow.call_id)
        .where(McpActionRow.id.in_(approvals))
    )
    async with system_role(session):
        found = (await session.execute(query)).all()
    return {
        approvals[action.id].id: McpActionSubject.model_validate(
            {
                "tool": action.tool,
                "summary": action.summary,
                "preview": AgentActionPreview.model_validate(action.preview),
                "preview_sha256": action.preview_sha256,
                "risk": action.risk,
                "status": action.status,
                "token_id": action.token_id,
                "token_name": token_name,
                "client_name": client_name,
                "expires_at": action.expires_at,
            }
        )
        for action, token_name, client_name in found
    }


async def _bank_subjects(
    session: AsyncSession, ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, BankChangeSubject]:
    """The bank-account changes approvals decide; admins list them too, so read as the system."""
    if not ids:
        return {}
    async with system_role(session):
        rows = (
            await session.scalars(select(BankChangeRequest).where(BankChangeRequest.id.in_(ids)))
        ).all()
    return {
        row.id: BankChangeSubject(
            account_masked=row.account_masked, reason=row.reason, status=row.status
        )
        for row in rows
    }


# Deciding


async def decide(  # noqa: PLR0913 - the decision, its version, the rules and the checks
    session: AsyncSession,
    principal: Principal,
    approval_id: uuid.UUID,
    body: DecisionRequest,
    expected_versions: frozenset[int],
    *,
    rules: RulesBook,
    checks: AgentActionChecks | None = None,
    executor: McpActionExecutor | None = None,
) -> Approval:
    """Approve or reject a request, and apply the decision to it.

    Args:
        session: The caller's session.
        principal: The caller.
        approval_id: The approval.
        body: The decision and its note.
        expected_versions: The versions the caller read (`If-Match`).
        rules: The payroll rules loaded at startup; finalizing a run checks its rules version.
        checks: The assistant's checks of a proposed action, run before anything is locked
            (an overdue proposal expires, a changed preview is sent to the chat's card).
        executor: The MCP server's check of a change an MCP client asked for, run before
            anything is locked (a changed preview is stored and shown in the inbox).

    Returns:
        The approval as it is now: decided, or, for a change an MCP client proposed that is past
        its deadline, closed as expired with its change (the caller commits that, then answers
        `expired_change`).

    Raises:
        NotFound: If the caller may not see the approval.
        ApprovalNotYours: If it is the caller's own request, waits for someone else, or is a
            payroll subject and the caller is not HR.
        FourEyes: If it finalizes a run the caller computed or submitted.
        ApprovalDecided: If it was already decided, cancelled or expired.
        PreconditionFailed: If it changed since the caller read it.
        InsufficientBalance: If the balance no longer covers approved leave.
        RulesChanged: If a run was computed under other rules than those loaded.
        PreviewChanged: If a proposed action's preview changed since it was shown.
    """
    approval = await _visible(session, approval_id)
    if not await may_decide(session, principal, approval):
        raise _refusal(principal, approval)
    approved = body.decision is Decision.APPROVE
    match approval.subject_type:
        case SubjectType.LEAVE_REQUEST:
            await lock_balance(session, approval.requested_by)
        case SubjectType.PAYROLL_RUN:
            await lock_run(session, approval.subject_id)
        case SubjectType.AGENT_ACTION:
            if checks is not None and approval.status is ApprovalStatus.PENDING:
                await checks.before_inbox_decision(
                    principal, approval.subject_id, approved=approved
                )
            await lock_run_of(session, approval.subject_id)
        case SubjectType.MCP_ACTION:
            if executor is not None and approval.status is ApprovalStatus.PENDING:
                await executor.before_inbox_decision(
                    principal, approval.subject_id, approved=approved
                )
            await lock_mcp_action(session, approval.subject_id)
        case _:
            pass
    async with system_role(session):
        await session.refresh(approval, with_for_update=True)
    if approval.status is not ApprovalStatus.PENDING:
        raise ApprovalDecided(f"This approval is already {approval.status}.")
    check_version(expected_versions, approval.version)
    payload = await _settle(
        session, principal, approval, approved=approved, note=body.note, rules=rules
    )
    if payload.get(EXPIRED_KEY):
        async with system_role(session):
            approval.status = ApprovalStatus.EXPIRED
        return (await to_approvals(session, [approval]))[0]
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
    # A proposed action's decision is the asker's own and tells nobody (no topic of its own).
    if (topic := DECIDED_TOPIC.get(approval.subject_type)) is not None:
        await record_event(
            session,
            topic,
            Aggregate(approval.subject_type, approval.subject_id),
            payload | {"approval_id": approval.id},
        )
    return (await to_approvals(session, [approval]))[0]


async def _settle(  # noqa: PLR0911, PLR0913 - a settler per subject; approval, decider, decision
    session: AsyncSession,
    principal: Principal,
    approval: ApprovalRow,
    *,
    approved: bool,
    note: str | None,
    rules: RulesBook,
) -> dict[str, Any]:
    subject = approval.subject_id
    match approval.subject_type:
        case SubjectType.LEAVE_REQUEST:
            return await settle_leave(session, subject, approved=approved, note=note)
        case SubjectType.REGULARISATION:
            return await settle_regularisation(session, subject, approved=approved, note=note)
        case SubjectType.PAYROLL_RUN:
            return await settle_payroll_run(
                session, subject, approved=approved, note=note, decider=principal, rules=rules
            )
        case SubjectType.BANK_CHANGE:
            return await settle_bank_change(session, subject, approved=approved, note=note)
        case SubjectType.REQUISITION:
            return await settle_requisition(session, subject, approved=approved, note=note)
        case SubjectType.RUBRIC:
            return await settle_rubric(
                session, subject, approved=approved, note=note, decider=principal
            )
        case SubjectType.AGENT_ACTION:
            return await settle_agent_action(
                session, subject, approved=approved, note=note, principal=principal
            )
        case SubjectType.MCP_ACTION:
            return await settle_mcp_action(
                session, approval, approved=approved, note=note, principal=principal
            )


async def decide_many(  # noqa: PLR0913 - the decisions, who takes them, the rules and the checks
    sessions: async_sessionmaker[AsyncSession],
    context: RequestContext,
    principal: Principal,
    body: BulkDecisionRequest,
    *,
    rules: RulesBook,
    checks: AgentActionChecks | None = None,
    executor: McpActionExecutor | None = None,
) -> BulkDecisionResult:
    """Take the same decision on several approvals, each in its own transaction.

    One failure (someone else decided first, a stale version, four eyes, a change past its
    deadline) does not undo the others; the result lists what happened to each, in the order
    given.
    """
    results = []
    decision = DecisionRequest(decision=body.decision, note=body.note)
    for item in body.items:
        try:
            async with transaction(sessions, context) as session:
                approval = await decide(
                    session,
                    principal,
                    item.id,
                    decision,
                    frozenset({item.version}),
                    rules=rules,
                    checks=checks,
                    executor=executor,
                )
        except Exception as exc:  # noqa: BLE001 - each failure becomes that item's result
            results.append(_failure(item.id, exc))
            continue
        if expired_change(approval):
            results.append(_failure(item.id, ApprovalDecided(EXPIRED_CHANGE)))
            continue
        results.append(BulkItemResult(id=item.id, status=HTTPStatus.OK, approval=approval))
    failed = sum(1 for result in results if result.approval is None)
    return BulkDecisionResult(results=results, succeeded=len(results) - failed, failed=failed)


def expired_change(approval: Approval) -> bool:
    """Whether a decision found an MCP client's change past its deadline and closed it."""
    return approval.subject_type is SubjectType.MCP_ACTION and (
        approval.status is ApprovalStatus.EXPIRED
    )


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
                # A proposed action expires instead (`expire_actions`); nobody is reminded.
                ApprovalRow.kind == ApprovalKind.BUSINESS,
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
