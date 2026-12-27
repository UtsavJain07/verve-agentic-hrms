"""Changes proposed over MCP, and their confirmation: in the client's form or in the inbox.

A write tool's first call stores its proposal (`ai.mcp_actions`, 15 minutes to decide) and asks
for confirmation: in the client's own form when the request declares form elicitation (an
input-required result with a signed state), else in the person's Approvals inbox. A confirmed
change runs once, as its person, on the `mcp` channel with the token's id.

The client answers the form by calling the tool again with the same arguments, the person's
answer and the state. The state is checked first (signature, expiry, token, person, arguments);
then the change's row is locked, and its status decides: a finished change returns how it
ended, an approved one is carried out, and a proposed one takes the answer. Approving recomputes
the preview: if the details changed since the form was shown, the person is asked again.
Declining, cancelling or rejecting leaves the change undone, and the result says so.
"""

import hmac
import uuid
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any, Final

import structlog
from pydantic import ValidationError
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verve.ai.llm.gateway import Gateway
from verve.ai.llm.structured import validation_detail
from verve.ai.tools.base import (
    ActionPreview,
    ActionResult,
    ProposedAction,
    ToolContext,
    ToolError,
    args_sha256,
)
from verve.ai.tools.execute import carry_out
from verve.ai.tools.previews import recompute
from verve.core.clock import unix_ms
from verve.core.context import RequestContext, mcp_context, system_context
from verve.core.db import session_clock, session_ids, transaction
from verve.core.rls import system_role
from verve.core.security import Principal
from verve.mcp.context import call_context, tool_context
from verve.mcp.errors import InvalidParams
from verve.mcp.protocol import (
    ElicitAction,
    ElicitRequest,
    ElicitRequestFormParams,
    ElicitResult,
    InputRequiredResult,
)
from verve.mcp.results import failure_result, report_result
from verve.mcp.schemas import (
    ActionStatusArgs,
    McpActionOutcome,
    McpActionReport,
    McpActionState,
    McpCallStatus,
    McpDeps,
    McpResult,
    McpToolCall,
)
from verve.mcp.state import StatePayload, StateRefused, open_state, sign_state
from verve.modules.approvals.engine import open_approval
from verve.modules.approvals.errors import PreviewChanged
from verve.modules.approvals.mcp_actions import (
    FINISHED,
    McpActionRow,
    McpActionStatus,
    McpDecisionChannel,
    lock_mcp_action,
)
from verve.modules.approvals.models import Approval, ApprovalStatus, ApproverRule, SubjectType
from verve.modules.audit import service as audit
from verve.modules.identity.models import User
from verve.modules.org.models import Employee
from verve.modules.payroll.rules import RulesBook

# How long a proposed change waits for its decision.
ACTION_TTL: Final = timedelta(minutes=15)
# An approved change not executed within this long is executed by the expiry job.
EXECUTION_GRACE: Final = timedelta(minutes=1)
# The longest confirmation message a client's form shows.
MESSAGE_MAX: Final = 500
NOTE_MAX: Final = 500
ERROR_CODE_MAX: Final = 60
ENTITY_TYPE: Final = "mcp_action"
SYSTEM_REASON: Final = "mcp_actions"
# The key of the one input request, and the form's fields and answers.
CONFIRM_KEY: Final = "confirm"
DECISION_FIELD: Final = "decision"
NOTE_FIELD: Final = "note"
APPROVE: Final = "approve"
REJECT: Final = "reject"
REQUESTED_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "properties": {
        DECISION_FIELD: {"type": "string", "title": "Decision", "enum": [APPROVE, REJECT]},
        NOTE_FIELD: {"type": "string", "title": "Note (optional)", "maxLength": NOTE_MAX},
    },
    "required": [DECISION_FIELD],
}
# Where a person decides a change waiting in the inbox, under PUBLIC_WEB_URL.
APPROVALS_PATH: Final = "/app/approvals"
ELLIPSIS: Final = "…"
CHANGED_PREFIX: Final = "The details changed: "
INBOX_MESSAGE: Final = (
    "Approval needed in Verve: {summary}. Approve or reject it in your Approvals inbox within 15 "
    "minutes, then ask for its status with get_action_status."
)
FORM_MESSAGE: Final = "Waiting for your confirmation in your client: {summary}."
APPROVED_MESSAGE: Final = (
    "Approved: {summary}. It is being carried out; ask for its status with get_action_status."
)
EXECUTED_MESSAGE: Final = "Done: {summary}."
FAILED_MESSAGE: Final = "Not done: {summary}. {detail}"
FAILED_DETAIL: Final = "It could not be carried out."
REJECTED_MESSAGE: Final = "Not carried out: {summary} was rejected, so nothing changed."
DECLINED_MESSAGE: Final = (
    "Not carried out: the confirmation of {summary} was declined, so nothing changed."
)
CANCELLED_MESSAGE: Final = (
    "Not carried out: the confirmation of {summary} was cancelled, so nothing changed."
)
EXPIRED_MESSAGE: Final = (
    "Not carried out: {summary} expired before it was confirmed, so nothing changed."
)
STATE_MISSING_MESSAGE: Final = "This call answers a confirmation, but its requestState is missing."
STATE_REFUSED_MESSAGE: Final = (
    "The requestState does not fit this call. Call the tool again without it to start over."
)
NO_SUCH_CHANGE: Final = "There is no such change."
PREVIEW_CHANGED_MESSAGE: Final = (
    "The details of this change are different now, so nothing was done. The approval shows the "
    "new details: check them before deciding."
)
OWNER_INACTIVE: Final = "owner-inactive"
OWNER_INACTIVE_DETAIL: Final = "The person who proposed it can no longer sign in."
# The activity status and error code of a call that settled or reported a change, by its status.
CALL_STATUSES: Final = {
    McpActionStatus.APPROVED: McpCallStatus.OK,
    McpActionStatus.EXECUTED: McpCallStatus.OK,
    McpActionStatus.FAILED: McpCallStatus.ERROR,
    McpActionStatus.REJECTED: McpCallStatus.REFUSED,
    McpActionStatus.EXPIRED: McpCallStatus.ERROR,
}
EXPIRED_CODE: Final = "expired"
NOT_FOUND_CODE: Final = "not-found"
INVALID_ARGS_CODE: Final = "invalid-args"

log = structlog.get_logger(__name__)


async def propose(
    deps: McpDeps, request: McpToolCall, proposal: ProposedAction, *, guard_flagged: bool
) -> McpResult:
    """Store a write tool's proposal and ask its person to confirm it.

    Args:
        deps: The request's dependencies.
        request: The call that proposed it.
        proposal: What the tool proposes, with its preview.
        guard_flagged: Whether the screen flagged the call's arguments.

    Returns:
        An input-required result when the request declares form elicitation; otherwise the
        change waits in the person's inbox and the result says so.
    """
    verified = request.verified
    employee_id = verified.principal.employee_id
    if employee_id is None:  # pragma: no cover - write tools are listed only with an employee
        raise InvalidParams(NO_SUCH_CHANGE)
    elicit = request.capabilities.form_elicitation
    context = call_context(verified, request_id=request.request_id, client_ip=request.client_ip)
    async with transaction(deps.sessions, context) as session:
        now = session_clock(session).now()
        action = McpActionRow(
            id=proposal.id,
            token_id=verified.token_id,
            user_id=verified.user_id,
            employee_id=employee_id,
            call_id=request.call_id,
            tool=proposal.tool,
            args=proposal.args,
            args_sha256=args_sha256(request.params.arguments),
            preview=proposal.preview.model_dump(mode="json"),
            preview_sha256=proposal.preview_sha256,
            risk=proposal.risk.value,
            summary=proposal.summary,
            status=McpActionStatus.PROPOSED,
            asked_via=McpDecisionChannel.ELICITATION if elicit else McpDecisionChannel.INBOX,
            expires_at=now + ACTION_TTL,
            action_ref=f"{verified.token_id}:{proposal.id}",
            created_at=now,
            updated_at=now,
        )
        session.add(action)
        await session.flush()
        await audit.record(
            session,
            action="mcp_action.proposed",
            entity_type=ENTITY_TYPE,
            entity_id=action.id,
            after={
                "tool": action.tool,
                "summary": action.summary,
                "risk": action.risk,
                "asked_via": action.asked_via,
                "expires_at": action.expires_at,
            },
        )
        if not elicit:
            await _ask_in_inbox(session, action)
    if elicit:
        return replace(_ask(deps, action), guard_flagged=guard_flagged)
    return replace(_reported(deps, action), guard_flagged=guard_flagged)


async def answer(deps: McpDeps, request: McpToolCall, *, guard_flagged: bool) -> McpResult:
    """Take the person's answer to a confirmation form: the retry of a write tool's call.

    Args:
        deps: The request's dependencies.
        request: The retry: the same name and arguments, the answer and the state.
        guard_flagged: Whether the screen flagged the call's arguments.

    Returns:
        How the change stands now: carried out, refused, expired, or asked again.

    Raises:
        InvalidParams: If the state is missing, does not verify, or names another call; nothing
            is done then.
    """
    params = request.params
    verified = request.verified
    if params.request_state is None:
        raise InvalidParams(STATE_MISSING_MESSAGE)
    try:
        state = open_state(
            params.request_state,
            key=deps.state_key,
            token_id=verified.token_id,
            user_id=verified.user_id,
            args_sha256=args_sha256(params.arguments),
            now=deps.clock.now(),
        )
    except StateRefused:
        raise InvalidParams(STATE_REFUSED_MESSAGE) from None
    response = (params.input_responses or {}).get(CONFIRM_KEY)
    context = call_context(verified, request_id=request.request_id, client_ip=request.client_ip)
    async with transaction(deps.sessions, context) as session:
        action = await lock_mcp_action(session, state.a)
        if action is None or action.user_id != verified.user_id or action.tool != params.name:
            raise InvalidParams(STATE_REFUSED_MESSAGE)
        settled = await _take_answer(
            deps, session, context, action, response, run_id=request.call_id, seen=state.p
        )
    if settled is None:
        executed = await _execute(
            deps.sessions,
            action.id,
            context,
            gateway=deps.gateway,
            rules=deps.rules,
            analytics_sessions=deps.analytics_sessions,
        )
        settled = _reported(deps, executed or action)
    return replace(settled, guard_flagged=guard_flagged)


async def execute_mcp_action(
    deps: McpDeps, action_id: uuid.UUID, *, context: RequestContext
) -> McpActionOutcome:
    """Execute an approved change, in its own transaction, as its person.

    A change already executed or failed returns how it ended; a change that is not approved is
    left alone, and its status says why nothing ran.

    Args:
        deps: The request's dependencies.
        action_id: The change.
        context: Its person's MCP context (`mcp_context`), with the change's token.

    Returns:
        How it ended, or where it stands.

    Raises:
        InvalidParams: If the context's person has no such change.
    """
    action = await _execute(
        deps.sessions,
        action_id,
        context,
        gateway=deps.gateway,
        rules=deps.rules,
        analytics_sessions=deps.analytics_sessions,
    )
    if action is None:
        raise InvalidParams(NO_SUCH_CHANGE)
    result = None if action.result is None else ActionResult.model_validate(action.result)
    return McpActionOutcome(
        action_id=action.id,
        status=action.status,
        result=action.result,
        error_code=action.error_code,
        message=None if result is None else result.detail,
    )


async def expire_actions(session: AsyncSession, when: datetime) -> int:
    """Expire the changes nobody decided by `when`, closing their approvals.

    Rows another transaction holds are skipped (`SKIP LOCKED`); the next run takes them.

    Args:
        session: A system session (the job's).
        when: The time the job was scheduled for.

    Returns:
        How many changes expired.
    """
    rows = (
        await session.scalars(
            select(McpActionRow)
            .where(
                McpActionRow.status == McpActionStatus.PROPOSED,
                McpActionRow.expires_at <= when,
            )
            .order_by(McpActionRow.id)
            .with_for_update(skip_locked=True)
        )
    ).all()
    for action in rows:
        await _expire(session, action, when)
    return len(rows)


async def execute_stale_actions(
    sessions: async_sessionmaker[AsyncSession],
    when: datetime,
    *,
    gateway: Gateway,
    rules: RulesBook,
) -> int:
    """Execute the changes approved over a minute before `when` and still not carried out.

    A crash between a decision's commit and the change's execution leaves it `approved`; each
    such change runs here, in its own transaction, as its person.

    Args:
        sessions: The session factory.
        when: The time the job was scheduled for.
        gateway: The model gateway, for the tool context.
        rules: The payroll rules, for the tool context.

    Returns:
        How many changes were carried out or failed.
    """
    async with transaction(sessions, system_context(SYSTEM_REASON)) as session:
        stale = (
            await session.scalars(
                select(McpActionRow.id)
                .where(
                    McpActionRow.status == McpActionStatus.APPROVED,
                    McpActionRow.updated_at <= when - EXECUTION_GRACE,
                )
                .order_by(McpActionRow.id)
            )
        ).all()
    ran = 0
    for action_id in stale:
        context = await _owner_context(sessions, action_id)
        if context is None:
            continue
        action = await _execute(
            sessions, action_id, context, gateway=gateway, rules=rules, analytics_sessions=None
        )
        ran += int(action is not None and action.status is not McpActionStatus.APPROVED)
    return ran


async def get_action_status(deps: McpDeps, request: McpToolCall) -> McpResult:
    """Answer `get_action_status`: where one of the caller's changes stands.

    A change past its deadline and still undecided is expired now; an approved change not yet
    carried out (a crash between its decision and its execution) is carried out now.

    Args:
        deps: The request's dependencies.
        request: The call.

    Returns:
        The change's report, or an error result when the caller has no such change.
    """
    try:
        args = ActionStatusArgs.model_validate(request.params.arguments)
    except ValidationError as invalid:
        return failure_result(validation_detail(invalid), error_code=INVALID_ARGS_CODE)
    verified = request.verified
    context = call_context(verified, request_id=request.request_id, client_ip=request.client_ip)
    async with transaction(deps.sessions, context) as session:
        action = await lock_mcp_action(session, args.action_id)
        if action is None or action.user_id != verified.user_id:
            return failure_result(NO_SUCH_CHANGE, error_code=NOT_FOUND_CODE)
        now = session_clock(session).now()
        if action.status is McpActionStatus.PROPOSED and action.expires_at <= now:
            await _expire(session, action, now)
    if action.status is McpActionStatus.APPROVED:
        # The change is carried out as the token that asked for it, whichever token asks after it.
        action = (
            await _execute(
                deps.sessions,
                action.id,
                replace(context, token_id=action.token_id),
                gateway=deps.gateway,
                rules=deps.rules,
                analytics_sessions=deps.analytics_sessions,
            )
            or action
        )
    return _reported(deps, action)


class McpExecutor:
    """The approvals inbox's way into MCP execution (`app.state.mcp`).

    It satisfies `modules.approvals.mcp_actions.McpActionExecutor`: before an inbox approval it
    checks the change's preview again, and after the decision commits, the approvals router hands
    it each approved change to execute.
    """

    def __init__(self, state: Any) -> None:
        """Create the executor.

        Args:
            state: The application's state, from which execution reads what it needs when it
                runs (the lifespan fills it after the executor is made).
        """
        self._state = state

    async def before_inbox_decision(
        self, principal: Principal, action_id: uuid.UUID, *, approved: bool
    ) -> None:
        """Store a changed preview before the inbox approves a change, and refuse the approval.

        It runs before the decision locks anything. The new preview is committed in a
        transaction of its own, so the approval shows it when the person looks again.

        Raises:
            PreviewChanged: If the preview changed since the change was asked for.
        """
        if not approved:
            return
        sessions: async_sessionmaker[AsyncSession] = self._state.sessions
        async with transaction(sessions, system_context(SYSTEM_REASON)) as session:
            action = await session.get(McpActionRow, action_id)
            clock = session_clock(session)
            ids = session_ids(session)
        if (
            action is None
            or action.user_id != principal.user_id
            or action.status is not McpActionStatus.PROPOSED
        ):
            return
        context = mcp_context(principal, token_id=action.token_id, request_id=None, client_ip=None)
        ctx = ToolContext(
            sessions=sessions,
            context=context,
            clock=clock,
            ids=ids,
            gateway=self._state.gateway,
            rules=self._state.payroll_rules,
            today=clock.today(),
            run_id=action.call_id,
            analytics_sessions=self._state.analytics_sessions,
        )
        try:
            fresh = await recompute(ctx, action.tool, action.args)
        except ToolError:
            # The decision goes ahead; carrying the change out then reports the problem.
            return
        if fresh.preview_sha256 == action.preview_sha256:
            return
        async with transaction(sessions, system_context(SYSTEM_REASON)) as session:
            locked = await lock_mcp_action(session, action_id)
            if locked is None or locked.status is not McpActionStatus.PROPOSED:
                return
            locked.preview = fresh.preview.model_dump(mode="json")
            locked.preview_sha256 = fresh.preview_sha256
        raise PreviewChanged(PREVIEW_CHANGED_MESSAGE)

    async def after_inbox_decision(
        self,
        action_id: uuid.UUID,
        *,
        approved: bool,
    ) -> None:
        """Execute a change the inbox approved; a rejection needs nothing more.

        A failure of the change itself is recorded on its row. Anything else (the database
        going away, say) is logged and left to the expiry job, which executes approved changes
        a minute later: the decision has committed already.
        """
        if not approved:
            return
        sessions: async_sessionmaker[AsyncSession] = self._state.sessions
        try:
            context = await _owner_context(sessions, action_id)
            if context is not None:
                await _execute(
                    sessions,
                    action_id,
                    context,
                    gateway=self._state.gateway,
                    rules=self._state.payroll_rules,
                    analytics_sessions=self._state.analytics_sessions,
                )
        except Exception as error:  # noqa: BLE001 - the expiry job retries; the decision stands
            log.warning("mcp_action_deferred", action_id=str(action_id), error=type(error).__name__)


# Asking


def confirmation_message(summary: str, preview: ActionPreview, *, changed: bool = False) -> str:
    """Return the form's message: the summary and the preview's lines, at most 500 characters."""
    lines = [summary]
    lines.extend(
        f"{row.label}: {row.after}"
        if row.before is None
        else f"{row.label}: {row.before} → {row.after}"
        for row in preview.rows
    )
    lines.extend(f"Warning: {flag}" for flag in preview.flags)
    lines.extend(preview.notes)
    text = (CHANGED_PREFIX if changed else "") + "\n".join(lines)
    if len(text) <= MESSAGE_MAX:
        return text
    return text[: MESSAGE_MAX - len(ELLIPSIS)].rstrip() + ELLIPSIS


def _ask(deps: McpDeps, action: McpActionRow, *, changed: bool = False) -> McpResult:
    """Return the input-required result that shows the person the confirmation form."""
    preview = ActionPreview.model_validate(action.preview)
    form = ElicitRequest(
        params=ElicitRequestFormParams(
            message=confirmation_message(action.summary, preview, changed=changed),
            requested_schema=REQUESTED_SCHEMA,
        )
    )
    state = StatePayload(
        a=action.id,
        t=action.token_id,
        u=action.user_id,
        h=action.args_sha256,
        p=action.preview_sha256,
        x=unix_ms(action.expires_at),
    )
    return McpResult(
        result=InputRequiredResult(
            input_requests={CONFIRM_KEY: form},
            request_state=sign_state(state, key=deps.state_key),
        ),
        status=McpCallStatus.INPUT_REQUIRED,
        action_id=action.id,
    )


async def _ask_in_inbox(session: AsyncSession, action: McpActionRow) -> None:
    """Open the change's approval in its person's own inbox, due when the change expires."""
    async with system_role(session):
        employee = await session.get(Employee, action.employee_id)
    if employee is None:  # pragma: no cover - the foreign key keeps the record
        raise InvalidParams(NO_SUCH_CHANGE)
    approval = await open_approval(
        session,
        subject_type=SubjectType.MCP_ACTION,
        subject_id=action.id,
        employee=employee,
        rule=ApproverRule.REQUESTER,
        due_at=action.expires_at,
    )
    # The approval gets its id when it is written.
    await session.flush()
    action.asked_via = McpDecisionChannel.INBOX
    action.approval_id = approval.id
    await session.flush()


# Deciding


async def _take_answer(  # noqa: PLR0911, PLR0913 - one return per way the answer can go
    deps: McpDeps,
    session: AsyncSession,
    context: RequestContext,
    action: McpActionRow,
    response: ElicitResult | None,
    *,
    run_id: uuid.UUID,
    seen: str,
) -> McpResult | None:
    """Apply the person's answer to a locked change; `None` means it is approved: run it.

    `seen` is the digest of the preview the answered form showed. An approval of an older preview
    than the stored one is not taken: the person is asked again with the preview that stands.
    """
    if action.status in FINISHED:
        return _reported(deps, action)
    if action.status is McpActionStatus.APPROVED:
        return None
    if action.asked_via is McpDecisionChannel.INBOX:
        return _reported(deps, action)
    now = session_clock(session).now()
    if action.expires_at <= now:
        await _expire(session, action, now)
        return _reported(deps, action)
    if response is None:
        return _ask(deps, action)
    if response.action is not ElicitAction.ACCEPT:
        cancelled = response.action is ElicitAction.CANCEL
        await _decide(session, action, approved=False, note=None, now=now)
        message = CANCELLED_MESSAGE if cancelled else DECLINED_MESSAGE
        return _reported(deps, action, message=message.format(summary=action.summary))
    content = response.content or {}
    decision = content.get(DECISION_FIELD)
    note = content.get(NOTE_FIELD)
    note = note[:NOTE_MAX] if isinstance(note, str) and note.strip() else None
    if not isinstance(decision, str) or decision not in {APPROVE, REJECT}:
        return _ask(deps, action)
    if decision == REJECT:
        await _decide(session, action, approved=False, note=note, now=now)
        return _reported(deps, action)
    if not hmac.compare_digest(seen, action.preview_sha256):
        return _ask(deps, action, changed=True)
    try:
        ctx = tool_context(deps, context, run_id=run_id)
        fresh = await recompute(ctx, action.tool, action.args)
    except ToolError as problem:
        slug = problem.failure.slug or problem.failure.kind.value.replace("_", "-")
        await _decide(session, action, approved=True, note=note, now=now)
        failure = ActionResult(
            action_id=action.id,
            tool=action.tool,
            ok=False,
            error=slug,
            detail=problem.failure.message,
        )
        await _record_execution(session, action, failure)
        return _reported(deps, action)
    if fresh.preview_sha256 != action.preview_sha256:
        action.preview = fresh.preview.model_dump(mode="json")
        action.preview_sha256 = fresh.preview_sha256
        await session.flush()
        return _ask(deps, action, changed=True)
    await _decide(session, action, approved=True, note=note, now=now)
    return None


async def _decide(
    session: AsyncSession, row: McpActionRow, *, approved: bool, note: str | None, now: datetime
) -> None:
    """Record the person's decision, given in their client's form, and audit it."""
    row.status = McpActionStatus.APPROVED if approved else McpActionStatus.REJECTED
    row.decided_via = McpDecisionChannel.ELICITATION
    row.decided_at = now
    row.decision_note = note
    await session.flush()
    # Each audit action is written as its own literal, so the audit vocabulary finds both.
    action = "mcp_action.rejected"
    if approved:
        action = "mcp_action.approved"
    await audit.record(
        session,
        action=action,
        entity_type=ENTITY_TYPE,
        entity_id=row.id,
        before={"status": McpActionStatus.PROPOSED},
        after={
            "status": row.status,
            "decided_via": McpDecisionChannel.ELICITATION,
            "note": note,
        },
    )


async def _expire(session: AsyncSession, action: McpActionRow, now: datetime) -> None:
    """End an undecided change past its deadline, and its pending approval with it."""
    action.status = McpActionStatus.EXPIRED
    await session.flush()
    await audit.record(
        session,
        action="mcp_action.expired",
        entity_type=ENTITY_TYPE,
        entity_id=action.id,
        before={"status": McpActionStatus.PROPOSED},
        after={"status": McpActionStatus.EXPIRED},
    )
    if action.approval_id is None:
        return
    async with system_role(session):
        await session.execute(
            update(Approval)
            .where(Approval.id == action.approval_id, Approval.status == ApprovalStatus.PENDING)
            .values(status=ApprovalStatus.EXPIRED, updated_at=now, version=Approval.version + 1),
            execution_options={"synchronize_session": False},
        )


# Executing


async def _execute(  # noqa: PLR0913 - keyword-only, one per part the change runs with
    sessions: async_sessionmaker[AsyncSession],
    action_id: uuid.UUID,
    context: RequestContext,
    *,
    gateway: Gateway,
    rules: RulesBook,
    analytics_sessions: async_sessionmaker[AsyncSession] | None,
) -> McpActionRow | None:
    """Carry out an approved change once, in its own transaction; return its row afterwards."""
    async with transaction(sessions, context) as session:
        action = await lock_mcp_action(session, action_id)
        if action is None or action.status is not McpActionStatus.APPROVED:
            return action
        clock = session_clock(session)
        ctx = ToolContext(
            sessions=sessions,
            context=context,
            clock=clock,
            ids=session_ids(session),
            gateway=gateway,
            rules=rules,
            today=clock.today(),
            run_id=action.call_id,
            analytics_sessions=analytics_sessions,
        )
        result = await carry_out(session, ctx, action)
        await _record_execution(session, action, result)
    return action


async def _record_execution(session: AsyncSession, row: McpActionRow, result: ActionResult) -> None:
    """Store how the change ended on its row, and audit it."""
    row.result = result.model_dump(mode="json")
    # Each audit action is written as its own literal, so the audit vocabulary finds both.
    action = "mcp_action.failed"
    if result.ok:
        action = "mcp_action.executed"
        row.status = McpActionStatus.EXECUTED
        row.executed_at = session_clock(session).now()
    else:
        row.status = McpActionStatus.FAILED
        row.error_code = (result.error or "failed")[:ERROR_CODE_MAX]
    await session.flush()
    await audit.record(
        session,
        action=action,
        entity_type=ENTITY_TYPE,
        entity_id=row.id,
        before={"status": McpActionStatus.APPROVED},
        after={"status": row.status, "code": result.code, "error": result.error},
    )


async def _owner_context(
    sessions: async_sessionmaker[AsyncSession], action_id: uuid.UUID
) -> RequestContext | None:
    """Return the MCP context a change runs in, its person as they are now.

    A change whose person can no longer sign in fails instead, and `None` is returned.
    """
    async with transaction(sessions, system_context(SYSTEM_REASON)) as session:
        found = (
            await session.execute(
                select(McpActionRow, User.role, User.employee_id, User.is_active)
                .join(User, User.id == McpActionRow.user_id)
                .where(McpActionRow.id == action_id)
            )
        ).one_or_none()
        if found is None:
            return None
        action, role, employee_id, active = found
        if active:
            principal = Principal(user_id=action.user_id, employee_id=employee_id, role=role)
            return mcp_context(principal, token_id=action.token_id, request_id=None, client_ip=None)
        locked = await lock_mcp_action(session, action_id)
        if locked is not None and locked.status is McpActionStatus.APPROVED:
            failure = ActionResult(
                action_id=locked.id,
                tool=locked.tool,
                ok=False,
                error=OWNER_INACTIVE,
                detail=OWNER_INACTIVE_DETAIL,
            )
            await _record_execution(session, locked, failure)
    return None


# Reporting


def report_of(
    deps: McpDeps, action: McpActionRow, *, message: str | None = None
) -> McpActionReport:
    """Return where a change stands, as its write tool and `get_action_status` report it."""
    result = None if action.result is None else ActionResult.model_validate(action.result)
    waiting = action.status is McpActionStatus.PROPOSED
    return McpActionReport(
        action_id=action.id,
        status=McpActionState.WAITING_APPROVAL if waiting else McpActionState(action.status),
        tool=action.tool,
        summary=action.summary,
        result=result,
        error_code=action.error_code,
        message=message or _message(action, result),
        approve_url=(
            f"{deps.settings.public_web_url}{APPROVALS_PATH}"
            if waiting and action.asked_via is McpDecisionChannel.INBOX
            else None
        ),
        expires_at=action.expires_at if waiting else None,
    )


def _reported(deps: McpDeps, action: McpActionRow, *, message: str | None = None) -> McpResult:
    """Return a call's result reporting a change, with what the activity log records."""
    report = report_of(deps, action, message=message)
    failed = action.status is McpActionStatus.FAILED
    if action.status is McpActionStatus.PROPOSED:
        status = McpCallStatus.APPROVAL_PENDING
    else:
        status = CALL_STATUSES[action.status]
    error_code = action.error_code if failed else None
    if action.status is McpActionStatus.EXPIRED:
        error_code = EXPIRED_CODE
    return McpResult(
        result=report_result(report, is_error=failed),
        status=status,
        action_id=action.id,
        error_code=error_code,
    )


def _message(action: McpActionRow, result: ActionResult | None) -> str:
    summary = action.summary
    match action.status:
        case McpActionStatus.PROPOSED:
            waiting = (
                INBOX_MESSAGE if action.asked_via is McpDecisionChannel.INBOX else FORM_MESSAGE
            )
            return waiting.format(summary=summary)
        case McpActionStatus.APPROVED:
            return APPROVED_MESSAGE.format(summary=summary)
        case McpActionStatus.EXECUTED:
            return EXECUTED_MESSAGE.format(summary=summary)
        case McpActionStatus.FAILED:
            detail = result.detail if result is not None and result.detail else FAILED_DETAIL
            return FAILED_MESSAGE.format(summary=summary, detail=detail)
        case McpActionStatus.REJECTED:
            return REJECTED_MESSAGE.format(summary=summary)
        case McpActionStatus.EXPIRED:
            return EXPIRED_MESSAGE.format(summary=summary)
