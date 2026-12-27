"""Routes of the approvals inbox.

Anyone signed in may list and read the approvals they may see (their own requests' too), and
decide the ones that are theirs to decide: managers what is named to them, HR and admins leave
and attendance corrections, only HR payroll runs (never the run's preparer or submitter),
bank-account changes, job openings and screening rubrics, and nobody their own request, except
the changes proposed for them by the assistant or an MCP client, which they alone confirm. A
decision needs `If-Match` with the approval's version; a bulk decision carries each item's
version in the body instead.

A change an MCP client proposed is carried out right after its approval commits, through the MCP
server's executor on `app.state.mcp`; one past its 15 minutes is closed as expired, and the
decision answers 409 once that is committed.
"""

import uuid
from collections.abc import Iterable
from typing import Annotated

from fastapi import APIRouter, Query, Response

from verve.core.context import ContextDep, CurrentPrincipal
from verve.core.db import SessionDep, SessionFactoryDep, transaction
from verve.core.etag import IfMatchDep, set_etag
from verve.core.pagination import DEFAULT_LIMIT, CursorQuery, LimitQuery, Page
from verve.core.payroll_rules import PayrollRulesDep
from verve.modules.approvals import service
from verve.modules.approvals.agent_actions import AgentActionChecksDep
from verve.modules.approvals.errors import ApprovalDecided
from verve.modules.approvals.mcp_actions import McpActionExecutor, McpActionExecutorDep
from verve.modules.approvals.models import ApprovalStatus, SubjectType
from verve.modules.approvals.schemas import (
    Approval,
    ApprovalDetail,
    BulkDecisionRequest,
    BulkDecisionResult,
    DecisionRequest,
)

router = APIRouter(prefix="/approvals", tags=["approvals"])


@router.get("", name="list_approvals")
async def list_approvals(
    principal: CurrentPrincipal,
    session: SessionDep,
    status: ApprovalStatus | None = None,
    mine: Annotated[
        bool, Query(description="Only those waiting for your decision (HR: also HR's).")
    ] = False,
    cursor: CursorQuery = None,
    limit: LimitQuery = DEFAULT_LIMIT,
) -> Page[Approval]:
    """List the approvals you may see: pending ones oldest first, others newest first."""
    items, next_cursor = await service.list_approvals(
        session, principal, status=status, mine=mine, cursor=cursor, limit=limit
    )
    return Page[Approval](items=items, next_cursor=next_cursor)


@router.post("/decide", name="decide_approvals")
async def decide_approvals(
    body: BulkDecisionRequest,
    principal: CurrentPrincipal,
    context: ContextDep,
    sessions: SessionFactoryDep,
    rules: PayrollRulesDep,
    checks: AgentActionChecksDep,
    executor: McpActionExecutorDep,
) -> BulkDecisionResult:
    """Take one decision on several approvals; each is decided, or fails, on its own."""
    result = await service.decide_many(
        sessions, context, principal, body, rules=rules, checks=checks, executor=executor
    )
    await _carry_out(executor, (item.approval for item in result.results if item.approval))
    return result


@router.get("/{approval_id}", name="get_approval")
async def get_approval(
    approval_id: uuid.UUID, principal: CurrentPrincipal, session: SessionDep, response: Response
) -> ApprovalDetail:
    """Return one approval, with the impact brief when you may decide it."""
    approval = await service.get_approval(session, principal, approval_id)
    set_etag(response, approval.version)
    return approval


@router.post("/{approval_id}/decide", name="decide_approval")
async def decide_approval(
    approval_id: uuid.UUID,
    body: DecisionRequest,
    principal: CurrentPrincipal,
    if_match: IfMatchDep,
    context: ContextDep,
    sessions: SessionFactoryDep,
    response: Response,
    rules: PayrollRulesDep,
    checks: AgentActionChecksDep,
    executor: McpActionExecutorDep,
) -> Approval:
    """Approve or reject; needs `If-Match` with the version you read.

    A proposed action whose preview changed since it was shown answers 409 `preview-changed`:
    decide it on the assistant's card, which shows the new preview. A change an MCP client asked
    for answers the same when its preview changed; the approval then shows the new one. A change
    an MCP client proposed more than 15 minutes ago answers 409 `approval-decided`: it expired.
    """
    async with transaction(sessions, context) as session:
        approval = await service.decide(
            session,
            principal,
            approval_id,
            body,
            if_match,
            rules=rules,
            checks=checks,
            executor=executor,
        )
    if service.expired_change(approval):
        raise ApprovalDecided(service.EXPIRED_CHANGE)
    await _carry_out(executor, [approval])
    set_etag(response, approval.version)
    return approval


async def _carry_out(executor: McpActionExecutor | None, decided: Iterable[Approval]) -> None:
    """Hand each MCP client's change approved here to the MCP server, which carries it out."""
    if executor is None:
        return
    for approval in decided:
        if (
            approval.subject_type is SubjectType.MCP_ACTION
            and approval.status is ApprovalStatus.APPROVED
        ):
            await executor.after_inbox_decision(approval.subject_id, approved=True)
