"""Executing an approved action exactly once.

`execute_action(ctx, action_id)` runs in one transaction as the asker (`agent_context`): it locks
the action's row, returns the stored result of an action already executed or failed, refuses an
action that is not approved by the run's own asker (`ActionRefused`), and otherwise calls the
domain service with the action's reference, so running it again never creates a second record.

A create (a leave request, an attendance correction) first looks for the record its reference
made: found, the result is rebuilt from it and nothing is written. A transition (cancelling
leave, deciding an approval) reads the record's state: already where the action would take it,
the result is that state. Either way a re-run after a crash is a no-op for committed work.

The runners (`RUNNERS`) take any `ActionRecord`: the assistant's actions and the changes an MCP
client proposed both are one, so an MCP change runs through exactly the same code, with the
MCP client's tool context (the person, on the `mcp` channel, with the token).
"""

import uuid
from collections.abc import Awaitable, Callable
from typing import Any, Final, Protocol

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from verve.ai.copilot.models import ActionStatus, AgentActionRow, AgentRunRow
from verve.ai.tools.approvals import DECIDABLE, DecideArgs, reference_of
from verve.ai.tools.base import ActionResult, ToolContext, ToolError
from verve.ai.tools.leave import LeaveRequestArgs, RequestLeaveArgs
from verve.ai.tools.references import (
    correction_code,
    not_found,
    resolve_approval,
    resolve_leave_request,
    resolve_leave_type,
)
from verve.ai.tools.time import RegularisationArgs
from verve.core.agent_faults import SimulatedCrash
from verve.core.db import session_clock, violated_constraint
from verve.core.errors import DomainError
from verve.modules.approvals import service as approvals_service
from verve.modules.approvals.models import Approval, ApprovalStatus, Decision, SubjectType
from verve.modules.approvals.schemas import DecisionRequest
from verve.modules.audit import service as audit
from verve.modules.leave import requests as leave_requests
from verve.modules.leave.models import LeaveRequest, RequestStatus
from verve.modules.leave.schemas import LeaveApplication
from verve.modules.org.cards import load_card
from verve.modules.time import service as time_service
from verve.modules.time.models import Regularisation

LEAVE_LINK: Final = "/app/leave"
ATTENDANCE_LINK: Final = "/app/attendance"
APPROVALS_LINK: Final = "/app/approvals"
FINISHED: Final = frozenset({ActionStatus.EXECUTED, ActionStatus.FAILED})
INVALID_ARGS_SLUG: Final = "action-args-invalid"
NOT_DECIDABLE_SLUG: Final = "approval-not-decidable"


class ActionRefused(Exception):
    """An action that is not approved, or was not approved by the run's own asker, never runs."""


class ActionRecord(Protocol):
    """An approved change a runner carries out: the assistant's action or an MCP client's."""

    @property
    def id(self) -> uuid.UUID:
        """The change's id."""

    @property
    def tool(self) -> str:
        """The write tool."""

    @property
    def action_ref(self) -> str:
        """The reference the record it creates carries, so it is created once."""

    @property
    def current_args(self) -> dict[str, Any]:
        """The arguments it is carried out with."""


type Runner = Callable[[AsyncSession, ToolContext, ActionRecord], Awaitable[ActionResult]]


async def execute_action(ctx: ToolContext, action_id: uuid.UUID) -> ActionResult:
    """Execute an approved action, or return the result it already has.

    Args:
        ctx: The run's tool context (the asker, the run).
        action_id: The approved action.

    Returns:
        How it ended: the record it made or changed, or the problem that stopped it.

    Raises:
        ActionRefused: If the action is not approved by the run's asker.
        SimulatedCrash: Right after the commit, when the run's faults say so (tests only).
    """
    async with ctx.transaction() as session:
        action = await _locked(session, action_id)
        if action.status in FINISHED:
            return stored_result(action)
        await _check_approved(session, ctx, action)
        result = await carry_out(session, ctx, action)
        await _record(session, action, result)
    if ctx.faults.crashes_after_commit(action.tool):
        raise SimulatedCrash(f"Injected crash after executing {action.tool}.")
    return result


def stored_result(action: AgentActionRow) -> ActionResult:
    """Return the result an executed or failed action stored."""
    if action.result is not None:
        return ActionResult.model_validate(action.result)
    return ActionResult(
        action_id=action.id,
        tool=action.tool,
        ok=action.status is ActionStatus.EXECUTED,
        error=action.error_code,
    )


async def _locked(session: AsyncSession, action_id: uuid.UUID) -> AgentActionRow:
    """Return the action's row, locked until the transaction ends; the asker sees only theirs."""
    action = await session.scalar(
        select(AgentActionRow)
        .where(AgentActionRow.id == action_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if action is None:
        raise ActionRefused("There is no such action for this asker.")
    return action


async def _check_approved(session: AsyncSession, ctx: ToolContext, action: AgentActionRow) -> None:
    """Refuse an action unless the run's own asker approved it, in this run's context."""
    if action.status is not ActionStatus.APPROVED:
        raise ActionRefused(f"The action is {action.status.value}, not approved.")
    run_user = await session.scalar(
        select(AgentRunRow.user_id).where(AgentRunRow.id == action.run_id)
    )
    asker = ctx.context.principal
    if action.decided_by is None or action.decided_by != run_user:
        raise ActionRefused("Only the run's own asker approves its actions.")
    if asker is None or asker.user_id != run_user or action.run_id != ctx.run_id:
        raise ActionRefused("An action runs only in its own run, as its asker.")


async def carry_out(session: AsyncSession, ctx: ToolContext, action: ActionRecord) -> ActionResult:
    """Run an approved change's runner; a problem it raises rolls its writes back and is the result.

    Args:
        session: The transaction the change runs in, as its person; the caller has locked the
            change's row and checked that it is approved.
        ctx: The person's tool context (the assistant's run, or the MCP client's call).
        action: The change.

    Returns:
        How it ended: the record it made or changed, or the problem that stopped it.
    """
    try:
        async with session.begin_nested():
            return await RUNNERS[action.tool](session, ctx, action)
    except DomainError as problem:
        return _failure(action, problem.slug, problem.detail)
    except ToolError as problem:
        slug = problem.failure.slug or problem.failure.kind.value.replace("_", "-")
        return _failure(action, slug, problem.failure.message)
    except ValidationError:
        return _failure(action, INVALID_ARGS_SLUG, "The action's arguments are no longer valid.")


async def _record(session: AsyncSession, row: AgentActionRow, result: ActionResult) -> None:
    """Store how the action ended on its row, and audit it."""
    row.status = ActionStatus.EXECUTED if result.ok else ActionStatus.FAILED
    row.result = result.model_dump(mode="json")
    # Each audit action is written as its own literal, so the audit vocabulary finds both.
    action = "agent_action.failed"
    if result.ok:
        action = "agent_action.executed"
        row.executed_at = session_clock(session).now()
    else:
        row.error_code = result.error
    await audit.record(
        session,
        action=action,
        entity_type="agent_action",
        entity_id=row.id,
        before={"status": ActionStatus.APPROVED},
        after={"status": row.status, "code": result.code, "error": result.error},
    )


def _failure(action: ActionRecord, slug: str, detail: str) -> ActionResult:
    return ActionResult(action_id=action.id, tool=action.tool, ok=False, error=slug, detail=detail)


# Creates: found by their reference first, so a second run inserts nothing.


async def _request_leave(
    session: AsyncSession, ctx: ToolContext, action: ActionRecord
) -> ActionResult:
    found = await leave_requests.request_by_agent_ref(session, action.action_ref)
    if found is None:
        args = RequestLeaveArgs.model_validate(action.current_args)
        leave_type = await resolve_leave_type(session, args.leave_type)
        body = LeaveApplication(
            leave_type_id=leave_type.id,
            start_date=args.start_date,
            end_date=args.end_date,
            start_half=args.start_half,
            end_half=args.end_half,
            reason=args.reason,
        )
        try:
            async with session.begin_nested():
                await leave_requests.request_leave(
                    session, ctx.principal, body, agent_action_ref=action.action_ref
                )
        except IntegrityError as clash:
            # The backstop: another execution made the record first; rebuild from it.
            if violated_constraint(clash) != leave_requests.AGENT_REF_INDEX:
                raise
        found = _required(await leave_requests.request_by_agent_ref(session, action.action_ref))
    return await leave_result(session, action, found)


async def leave_result(
    session: AsyncSession, action: ActionRecord, request: LeaveRequest
) -> ActionResult:
    """Return the result of an action that made a leave request, rebuilt from the request."""
    return ActionResult(
        action_id=action.id,
        tool=action.tool,
        ok=True,
        code=request.code,
        status=request.status.value,
        link=LEAVE_LINK,
        approver=await _approver(session, SubjectType.LEAVE_REQUEST, request.id),
    )


async def _request_regularisation(
    session: AsyncSession, ctx: ToolContext, action: ActionRecord
) -> ActionResult:
    ref = action.action_ref
    found = await time_service.regularisation_by_agent_ref(session, ref)
    if found is None:
        args = RegularisationArgs.model_validate(action.current_args)
        try:
            async with session.begin_nested():
                await time_service.request_regularisation(
                    session, ctx.principal, args.correction(), agent_action_ref=ref
                )
        except IntegrityError as clash:
            if violated_constraint(clash) != time_service.AGENT_REF_INDEX:
                raise
        found = _required(await time_service.regularisation_by_agent_ref(session, ref))
    return await correction_result(session, action, found)


async def correction_result(
    session: AsyncSession, action: ActionRecord, correction: Regularisation
) -> ActionResult:
    """Return the result of an action that made a correction, rebuilt from the correction."""
    card = await load_card(session, correction.employee_id)
    code = correction_code(card.code, correction.work_date) if card is not None else None
    return ActionResult(
        action_id=action.id,
        tool=action.tool,
        ok=True,
        code=code,
        status=correction.status.value,
        link=ATTENDANCE_LINK,
        approver=await _approver(session, SubjectType.REGULARISATION, correction.id),
    )


def _required[T](found: T | None) -> T:
    """Return the record a reference made; it exists once the insert ran or clashed."""
    if found is None:
        raise RuntimeError("The record of an executed action is missing.")
    return found


async def _approver(
    session: AsyncSession, subject_type: SubjectType, subject_id: uuid.UUID
) -> str | None:
    """Return the name of whoever the record's pending approval waits for; `None` for nobody."""
    approver_id = await session.scalar(
        select(Approval.approver_id)
        .where(
            Approval.subject_type == subject_type,
            Approval.subject_id == subject_id,
            Approval.status == ApprovalStatus.PENDING,
        )
        .order_by(Approval.id.desc())
        .limit(1)
    )
    card = await load_card(session, approver_id) if approver_id is not None else None
    return card.name if card is not None else None


# Transitions: the state the record is in is the guard.


async def _cancel_leave_request(
    session: AsyncSession, ctx: ToolContext, action: ActionRecord
) -> ActionResult:
    args = LeaveRequestArgs.model_validate(action.current_args)
    row = await resolve_leave_request(session, args.request)
    if row.employee_id != ctx.principal.employee_id:
        raise not_found()
    if row.status is not RequestStatus.CANCELLED:
        await leave_requests.cancel_request(session, ctx.principal, row.id)
    return ActionResult(
        action_id=action.id,
        tool=action.tool,
        ok=True,
        code=row.code,
        status=RequestStatus.CANCELLED.value,
        link=LEAVE_LINK,
    )


async def _decide_approval(
    session: AsyncSession, ctx: ToolContext, action: ActionRecord
) -> ActionResult:
    args = DecideArgs.model_validate(action.current_args)
    row = await resolve_approval(session, ctx, args.approval)
    if row.subject_type not in DECIDABLE:
        return _failure(
            action,
            NOT_DECIDABLE_SLUG,
            "Only leave requests and attendance corrections are decided here.",
        )
    wanted = (
        ApprovalStatus.APPROVED if args.decision is Decision.APPROVE else ApprovalStatus.REJECTED
    )
    if row.status is not wanted:
        await approvals_service.decide(
            session,
            ctx.principal,
            row.id,
            DecisionRequest(decision=args.decision, note=args.note),
            frozenset({row.version}),
            rules=ctx.rules,
        )
    (decided,) = await approvals_service.to_approvals(session, [row])
    return ActionResult(
        action_id=action.id,
        tool=action.tool,
        ok=True,
        code=reference_of(decided),
        status=decided.status.value,
        link=APPROVALS_LINK,
    )


RUNNERS: Final[dict[str, Runner]] = {
    "request_leave": _request_leave,
    "cancel_leave_request": _cancel_leave_request,
    "request_regularisation": _request_regularisation,
    "decide_approval": _decide_approval,
}
