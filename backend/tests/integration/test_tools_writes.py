"""The assistant's write tools on the seeded company: proposals, previews and execution.

A write tool only proposes: its preview says what would change and nothing is written. An
approved proposal is executed once, as its asker, through the domain's own services, and
`execute_action` refuses anything else: an action still proposed, rejected, expired or
cancelled, one decided by someone other than the run's user, or one run in another person's
context.
"""

import uuid
from typing import Any, Final, LiteralString

import pytest

from testkit.databases import Database, fetch_all
from testkit.rls import persona_principals
from testkit.tools import stage_action, tool_context, tool_sessions
from verve.ai.copilot.models import ActionStatus
from verve.ai.tools import ProposedAction, Risk, ToolContext, ToolError, ToolErrorKind, call_tool
from verve.ai.tools.base import proposal_id
from verve.ai.tools.execute import ActionRefused, execute_action
from verve.ai.tools.previews import recompute
from verve.core.agent_faults import SimulatedCrash, parse_agent_faults
from verve.modules.identity.schemas import Persona

PRIYA_PENDING: Final = "LV-0154"
CASUAL: Final = {
    "leave_type": "CL",
    "start_date": "2026-10-29",
    "end_date": "2026-10-30",
    "reason": "Family function",
}
# Priya's pending casual leave covers 23 and 24 November.
OVERLAPPING: Final = CASUAL | {"start_date": "2026-11-24", "end_date": "2026-11-25"}
# Priya's 19 October has a clock-in and no clock-out.
CORRECTION: Final = {"work_date": "2026-10-19", "check_in": "09:31", "check_out": "18:30"}
COUNT_REQUESTS: Final = "SELECT count(*) FROM app.leave_requests"


async def proposal(ctx: ToolContext, tool: str, args: dict[str, Any]) -> ProposedAction:
    """Call a write tool and return its proposal."""
    result = await call_tool(ctx, tool, args)
    assert result.ok, result.text
    assert result.proposal is not None
    return result.proposal


async def staged(company: Database, ctx: ToolContext, tool: str, args: dict[str, Any]) -> uuid.UUID:
    """Propose an action and store it as approved by its asker; return its id."""
    return stage_action(company.owner_url, ctx, await proposal(ctx, tool, args))


def count(company: Database, query: LiteralString, *params: Any) -> int:
    ((found,),) = fetch_all(company.owner_url, query, params)
    return int(found)


def action_row(company: Database, action_id: uuid.UUID) -> tuple[Any, ...]:
    ((row),) = fetch_all(
        company.owner_url,
        "SELECT status, error_code, executed_at IS NOT NULL, result FROM ai.agent_actions "
        "WHERE id = %s",
        (action_id,),
    )
    return row


async def test_a_leave_proposal_previews_the_cost_and_writes_nothing(company: Database) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    before = count(company, COUNT_REQUESTS)
    async with tool_sessions(company.app_url) as sessions:
        ctx = tool_context(sessions, priya)
        action = await proposal(ctx, "request_leave", CASUAL)

    rows = {row.label: (row.before, row.after) for row in action.preview.rows}
    assert action.id == proposal_id(ctx.run_id, "t1", 1)
    assert action.risk is Risk.LOW
    assert action.preview_sha256 == action.preview.sha256
    assert action.summary == "Casual leave, Thu 29 Oct \u2013 Fri 30 Oct 2026, 2 days"
    assert rows["Casual leave balance"] == ("8 days", "6 days")
    assert action.preview.flags == []
    assert count(company, COUNT_REQUESTS) == before


async def test_an_overlapping_leave_is_proposed_blocked_and_an_edit_to_it_refused(
    company: Database,
) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    async with tool_sessions(company.app_url) as sessions:
        ctx = tool_context(sessions, priya)
        action = await proposal(ctx, "request_leave", OVERLAPPING)
        with pytest.raises(ToolError) as refused:
            await recompute(ctx, "request_leave", OVERLAPPING, strict=True)

    assert f"Blocked: the dates overlap {PRIYA_PENDING}" in action.preview.flags
    assert action.risk is Risk.MEDIUM
    assert refused.value.failure.kind is ToolErrorKind.INVALID_ARGS


async def test_the_same_arguments_give_the_same_preview(company: Database) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    async with tool_sessions(company.app_url) as sessions:
        ctx = tool_context(sessions, priya)
        first = await proposal(ctx, "request_leave", CASUAL)
        again = await recompute(ctx, "request_leave", CASUAL)

    assert again.preview_sha256 == first.preview_sha256
    assert again.risk is first.risk


@pytest.mark.parametrize(
    ("args", "kind"),
    [
        (CASUAL | {"leave_type": "XX"}, ToolErrorKind.INVALID_ARGS),
        (CASUAL | {"reason": ""}, ToolErrorKind.INVALID_ARGS),
        (CASUAL | {"extra": 1}, ToolErrorKind.INVALID_ARGS),
    ],
)
async def test_an_edit_is_validated_like_a_call(
    company: Database, args: dict[str, Any], kind: ToolErrorKind
) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    async with tool_sessions(company.app_url) as sessions:
        with pytest.raises(ToolError) as refused:
            await recompute(tool_context(sessions, priya), "request_leave", args, strict=True)

    assert refused.value.failure.kind is kind


async def test_a_write_tool_the_asker_does_not_bind_is_not_recomputed(company: Database) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    args = {"approval": PRIYA_PENDING, "decision": "approve"}
    async with tool_sessions(company.app_url) as sessions:
        with pytest.raises(ToolError) as refused:
            await recompute(tool_context(sessions, priya), "decide_approval", args)

    assert refused.value.failure.kind is ToolErrorKind.NOT_PERMITTED


async def test_cancelling_is_medium_risk_and_only_for_the_askers_own_leave(
    company: Database,
) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    async with tool_sessions(company.app_url) as sessions:
        ctx = tool_context(sessions, priya)
        own = await proposal(ctx, "cancel_leave_request", {"request": PRIYA_PENDING})
        other = await call_tool(ctx, "cancel_leave_request", {"request": "LV-0145"})

    rows = {row.label: (row.before, row.after) for row in own.preview.rows}
    assert own.risk is Risk.MEDIUM
    assert rows["Status"] == ("pending", "cancelled")
    assert other.error is not None
    assert other.error.kind is ToolErrorKind.NOT_FOUND


async def test_a_correction_previews_the_days_status_before_and_after(company: Database) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    async with tool_sessions(company.app_url) as sessions:
        ctx = tool_context(sessions, priya)
        action = await proposal(ctx, "request_regularisation", CORRECTION)
        future = await proposal(
            ctx, "request_regularisation", CORRECTION | {"work_date": "2026-10-28"}
        )

    rows = {row.label: (row.before, row.after) for row in action.preview.rows}
    assert action.risk is Risk.LOW
    assert rows["Status"] == ("needs a correction", "present")
    assert rows["Clock-in"] == ("09:31", "09:31")
    assert rows["Time worked"] == (None, "8 h 59 min")
    assert future.preview.flags == ["Blocked: Only days that have begun can be corrected."]


async def test_a_decision_is_medium_risk_and_a_rejection_high(company: Database) -> None:
    arjun = persona_principals(company.owner_url)[Persona.ARJUN]
    async with tool_sessions(company.app_url) as sessions:
        ctx = tool_context(sessions, arjun)
        approve = await proposal(
            ctx, "decide_approval", {"approval": PRIYA_PENDING, "decision": "approve"}
        )
        reject = await proposal(
            ctx, "decide_approval", {"approval": "Priya Nair", "decision": "reject"}
        )

    labels = [row.label for row in approve.preview.rows]
    assert approve.risk is Risk.MEDIUM
    assert reject.risk is Risk.HIGH
    assert "Lowest team coverage" in labels
    assert approve.summary.startswith(f"Approve {PRIYA_PENDING}: leave request of Priya Nair")


# Execution


async def test_an_approved_leave_request_is_executed_as_the_asker(company: Database) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    async with tool_sessions(company.app_url) as sessions:
        ctx = tool_context(sessions, priya)
        action_id = await staged(company, ctx, "request_leave", CASUAL)
        result = await execute_action(ctx, action_id)

    assert result.ok
    assert (result.status, result.link, result.approver) == ("pending", "/app/leave", "Arjun Mehta")
    status, error, executed, stored = action_row(company, action_id)
    assert (status, error, executed) == ("executed", None, True)
    assert stored["code"] == result.code
    audited = fetch_all(
        company.owner_url,
        "SELECT action, channel FROM audit.audit_log WHERE run_id = %s ORDER BY seq",
        (ctx.run_id,),
    )
    assert ("leave_request.created", "agent") in audited
    assert ("agent_action.executed", "agent") in audited


@pytest.mark.parametrize(
    "status",
    [ActionStatus.PROPOSED, ActionStatus.REJECTED, ActionStatus.EXPIRED, ActionStatus.CANCELLED],
)
async def test_an_action_that_is_not_approved_is_refused(
    company: Database, status: ActionStatus
) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    before = count(company, COUNT_REQUESTS)
    async with tool_sessions(company.app_url) as sessions:
        ctx = tool_context(sessions, priya)
        action = await proposal(ctx, "request_leave", CASUAL)
        action_id = stage_action(company.owner_url, ctx, action, status=status)
        with pytest.raises(ActionRefused):
            await execute_action(ctx, action_id)

    assert action_row(company, action_id)[0] == status.value
    assert count(company, COUNT_REQUESTS) == before


async def test_an_action_decided_by_someone_other_than_the_runs_user_is_refused(
    company: Database,
) -> None:
    people = persona_principals(company.owner_url)
    priya, arjun = people[Persona.PRIYA], people[Persona.ARJUN]
    async with tool_sessions(company.app_url) as sessions:
        ctx = tool_context(sessions, priya)
        action = await proposal(ctx, "request_leave", CASUAL)
        # Arjun's action in Priya's run: decided by Arjun, who is not the run's user.
        action_id = stage_action(company.owner_url, ctx, action, decider=arjun)
        arjuns = tool_context(sessions, arjun, run_id=ctx.run_id)
        with pytest.raises(ActionRefused):
            await execute_action(arjuns, action_id)
        with pytest.raises(ActionRefused):
            await execute_action(ctx, action_id)

    assert action_row(company, action_id)[0] == "approved"


async def test_another_persons_context_never_executes_an_action(company: Database) -> None:
    people = persona_principals(company.owner_url)
    priya, arjun = people[Persona.PRIYA], people[Persona.ARJUN]
    async with tool_sessions(company.app_url) as sessions:
        ctx = tool_context(sessions, priya)
        action_id = await staged(company, ctx, "request_leave", CASUAL)
        with pytest.raises(ActionRefused):
            await execute_action(tool_context(sessions, arjun, run_id=ctx.run_id), action_id)

    assert action_row(company, action_id)[0] == "approved"


async def test_a_domain_problem_fails_the_action_and_changes_nothing_else(
    company: Database,
) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    before = count(company, COUNT_REQUESTS)
    async with tool_sessions(company.app_url) as sessions:
        ctx = tool_context(sessions, priya)
        action_id = stage_action(
            company.owner_url, ctx, await proposal(ctx, "request_leave", OVERLAPPING)
        )
        result = await execute_action(ctx, action_id)
        again = await execute_action(ctx, action_id)

    assert (result.ok, result.error) == (False, "leave-overlap")
    assert again == result
    assert action_row(company, action_id)[:3] == ("failed", "leave-overlap", False)
    assert count(company, COUNT_REQUESTS) == before
    failed = fetch_all(
        company.owner_url,
        "SELECT count(*) FROM audit.audit_log WHERE run_id = %s AND action = %s",
        (ctx.run_id, "agent_action.failed"),
    )
    assert failed == [(1,)]


async def test_a_cancellation_and_a_decision_are_executed_as_their_askers(
    company: Database,
) -> None:
    people = persona_principals(company.owner_url)
    async with tool_sessions(company.app_url) as sessions:
        priya = tool_context(sessions, people[Persona.PRIYA])
        cancel = stage_action(
            company.owner_url,
            priya,
            await proposal(priya, "cancel_leave_request", {"request": PRIYA_PENDING}),
        )
        cancelled = await execute_action(priya, cancel)
        arjun = tool_context(sessions, people[Persona.ARJUN])
        decide = await staged(
            company, arjun, "decide_approval", {"approval": "LV-0153", "decision": "approve"}
        )
        approved = await execute_action(arjun, decide)

    assert (cancelled.ok, cancelled.code, cancelled.status) == (True, PRIYA_PENDING, "cancelled")
    assert (approved.ok, approved.code, approved.status) == (True, "LV-0153", "approved")
    states = fetch_all(
        company.owner_url,
        "SELECT code, status FROM app.leave_requests WHERE code IN ('LV-0153', 'LV-0154') "
        "ORDER BY code",
    )
    assert states == [("LV-0153", "approved"), ("LV-0154", "cancelled")]


async def test_a_correction_is_executed_and_waits_for_the_manager(company: Database) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    async with tool_sessions(company.app_url) as sessions:
        ctx = tool_context(sessions, priya)
        action_id = stage_action(
            company.owner_url, ctx, await proposal(ctx, "request_regularisation", CORRECTION)
        )
        result = await execute_action(ctx, action_id)

    assert result.ok
    assert (result.code, result.status) == ("RG-EMP-1028-20261019", "pending")
    assert result.approver == "Arjun Mehta"


async def test_a_crash_right_after_the_commit_leaves_the_work_done_once(
    company: Database,
) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    faults = parse_agent_faults("crash_after_commit:request_leave")
    async with tool_sessions(company.app_url) as sessions:
        ctx = tool_context(sessions, priya, faults=faults)
        action_id = await staged(company, ctx, "request_leave", CASUAL)
        with pytest.raises(SimulatedCrash):
            await execute_action(ctx, action_id)
        # The re-run after the crash finds the stored result and makes nothing new.
        again = await execute_action(ctx, action_id)

    made = count(
        company,
        "SELECT count(*) FROM app.leave_requests WHERE agent_action_ref = %s",
        f"{ctx.run_id}:{action_id}",
    )
    assert again.ok
    assert again.code is not None
    assert made == 1
