"""A process killed while a run waits for approval: another process finishes the run, once.

J7's turn runs on the graph with the fake model under one process's supervisor until it waits for
Priya's decision. That process is torn down as a kill would (its supervisor's tasks cancelled,
nothing finished, no shutdown step); a second process with another owner starts on the same
database and runs its startup recovery, Priya approves, and the second process resumes the run
from its checkpoint and executes the action: one leave request, one audit row for it on the agent
channel, one `action.executed` event.
"""

import uuid
from typing import Final

from testkit.copilot import J7_MESSAGE
from testkit.copilot_runs import (
    LEASE_START,
    actions_of,
    as_user,
    ask,
    copilot_on,
    events_of,
    preview_digest,
    status_of,
    types_of,
    until_status,
)
from testkit.databases import Database, fetch_all
from testkit.rls import persona_principals
from verve.ai.copilot import actions
from verve.ai.copilot.graph import GRAPH
from verve.ai.copilot.models import ActionStatus, RunStatus
from verve.ai.copilot.schemas import ActionDecision
from verve.ai.copilot.state import DecisionKind
from verve.core.clock import FrozenClock
from verve.modules.identity.schemas import Persona

LEAVE_BY_REF: Final = "SELECT id FROM app.leave_requests WHERE agent_action_ref = %s"
AUDITED: Final = (
    "SELECT channel, run_id FROM audit.audit_log "
    "WHERE action = 'leave_request.created' AND entity_id = %s"
)


async def test_a_run_waiting_for_approval_outlives_its_process(company: Database) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    leases = FrozenClock(LEASE_START)
    async with copilot_on(
        company, graph=GRAPH, lease_clock=leases, owner="api:a:1:00000001"
    ) as first:
        run_id = await ask(first.sessions, priya, J7_MESSAGE)
        await first.copilot.supervisor.start()
        first.copilot.supervisor.nudge()
        await until_status(company, run_id, RunStatus.WAITING_APPROVAL)
        # Killed: its tasks are cancelled where they stand and nothing is finished.
        await first.copilot.supervisor.stop()
    assert first.runtime.started[run_id] == 1
    ((action_id, status),) = actions_of(company, run_id)
    assert status is ActionStatus.PROPOSED
    assert fetch_all(company.owner_url, LEAVE_BY_REF, (f"{run_id}:{action_id}",)) == []

    async with copilot_on(
        company, graph=GRAPH, lease_clock=leases, owner="api:b:2:00000002"
    ) as second:
        await second.copilot.supervisor.start()
        assert status_of(company, run_id) is RunStatus.WAITING_APPROVAL
        async with as_user(second.sessions, priya) as session:
            await actions.decide_actions(
                session, priya, run_id, [approve(company, action_id)], deps=second.deps
            )
        second.copilot.supervisor.nudge()
        await until_status(company, run_id, RunStatus.COMPLETED)
    assert second.runtime.resumed[run_id] == 1
    assert second.runtime.started[run_id] == 0
    assert second.runtime.steps_of(run_id)["execute"] == 1

    ((leave_id,),) = fetch_all(company.owner_url, LEAVE_BY_REF, (f"{run_id}:{action_id}",))
    assert fetch_all(company.owner_url, AUDITED, (leave_id,)) == [("agent", run_id)]
    assert types_of(company, run_id).count("action.executed") == 1
    assert actions_of(company, run_id) == [(action_id, ActionStatus.EXECUTED)]
    (executed,) = [
        data for _, kind, data in events_of(company, run_id) if kind == "action.executed"
    ]
    assert executed["ok"] is True
    assert executed["action_id"] == str(action_id)


def approve(company: Database, action_id: uuid.UUID) -> ActionDecision:
    return ActionDecision.model_validate(
        {
            "action_id": action_id,
            "decision": DecisionKind.APPROVE,
            "preview_sha256": preview_digest(company, action_id),
        }
    )
