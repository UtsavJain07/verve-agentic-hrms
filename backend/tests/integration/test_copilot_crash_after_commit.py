"""A crash right after an action's commit: the resumed run finds the record and makes no other.

With `crash_after_commit` the executor dies (`SimulatedCrash`) after `execute_action` commits the
leave request and before the `execute` step's checkpoint is written, and the supervisor dies with
it. Real time then moves past the lease, recovery marks the run interrupted, Priya resumes it, and
another process runs `execute` again: the action is already executed, its stored result is sent,
and there is still one leave request. The same holds with the action's mark removed by hand: the
leave request's unique `agent_action_ref` stops a second insert and the result is rebuilt from it.
"""

import uuid
from typing import Final

from testkit.copilot import J7_MESSAGE
from testkit.copilot_runs import (
    LEASE_START,
    Harness,
    actions_of,
    as_user,
    ask,
    copilot_on,
    events_of,
    expire_leases,
    preview_digest,
    status_of,
    until,
)
from testkit.databases import Database, fetch_all
from testkit.rls import persona_principals
from verve.ai.copilot import actions, runs
from verve.ai.copilot.graph import GRAPH
from verve.ai.copilot.models import ActionStatus, RunStatus
from verve.ai.copilot.runtime.base import Finished
from verve.ai.copilot.schemas import ActionDecision
from verve.ai.copilot.state import DecisionKind
from verve.core.agent_faults import SimulatedCrash
from verve.core.clock import FrozenClock
from verve.core.security import Principal
from verve.modules.identity.schemas import Persona

LEAVE_BY_REF: Final = "SELECT id FROM app.leave_requests WHERE agent_action_ref = %s"
UNMARK: Final = (
    "UPDATE ai.agent_actions SET status = 'approved', result = NULL, executed_at = NULL "
    "WHERE id = %s RETURNING id"
)
CONFIRMED: Final = "is waiting for Arjun Mehta's approval."


async def test_a_crash_after_the_commit_leaves_one_leave_request(company: Database) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    leases = FrozenClock(LEASE_START)
    run_id, action_id = await crash_after_approval(company, priya, leases)

    resumed = await resume_elsewhere(company, priya, leases, run_id)

    assert actions_of(company, run_id) == [(action_id, ActionStatus.EXECUTED)]
    assert_one_leave_request(company, run_id, action_id)
    assert resumed.state.answer[-1].text.endswith(CONFIRMED)


async def test_without_the_actions_mark_the_record_is_still_found(company: Database) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    leases = FrozenClock(LEASE_START)
    run_id, action_id = await crash_after_approval(company, priya, leases)
    assert fetch_all(company.owner_url, UNMARK, (action_id,)) == [(action_id,)]

    resumed = await resume_elsewhere(company, priya, leases, run_id)

    assert actions_of(company, run_id) == [(action_id, ActionStatus.EXECUTED)]
    assert_one_leave_request(company, run_id, action_id)
    assert resumed.state.answer[-1].text.endswith(CONFIRMED)


async def crash_after_approval(
    company: Database, priya: Principal, leases: FrozenClock
) -> tuple[uuid.UUID, uuid.UUID]:
    """Run J7's turn to its approval, approve, and let the execution crash after its commit."""
    async with copilot_on(
        company,
        graph=GRAPH,
        faults="crash_after_commit:request_leave",
        lease_clock=leases,
        owner="api:a:1:00000001",
    ) as dying:
        run_id = await ask(dying.sessions, priya, J7_MESSAGE)
        await runs.execute_turn(dying.deps, run_id)
        ((action_id, _),) = actions_of(company, run_id)
        await approve(dying, priya, run_id, action_id)
        supervisor = dying.copilot.supervisor
        await supervisor.start()
        supervisor.nudge()
        # The claiming loop takes the run as soon as it starts; wait for the crash it causes.
        await until(lambda: supervisor.crashed is not None, "the injected crash")
        await supervisor.drain()
        assert isinstance(supervisor.crashed, SimulatedCrash)
        assert not supervisor.running
        expire_leases(dying)
    assert status_of(company, run_id) is RunStatus.RUNNING
    assert actions_of(company, run_id) == [(action_id, ActionStatus.EXECUTED)]
    assert fetch_all(company.owner_url, LEAVE_BY_REF, (f"{run_id}:{action_id}",)) != []
    assert executed_events(company, run_id) == []
    return run_id, action_id


async def resume_elsewhere(
    company: Database, priya: Principal, leases: FrozenClock, run_id: uuid.UUID
) -> Finished:
    """Recover the run in another process, resume it as Priya and run it to its end."""
    async with copilot_on(
        company, graph=GRAPH, lease_clock=leases, owner="api:b:2:00000002"
    ) as second:
        assert await runs.recover_expired(second.sessions, leases) == 1
        assert status_of(company, run_id) is RunStatus.INTERRUPTED
        async with as_user(second.sessions, priya) as session:
            await runs.resume_run(session, priya, run_id)
        outcome = await runs.execute_turn(second.deps, run_id)
        assert second.runtime.steps_of(run_id) == {"execute": 1, "confirm": 1}
    assert isinstance(outcome, Finished)
    assert status_of(company, run_id) is RunStatus.COMPLETED
    (sent,) = executed_events(company, run_id)
    assert sent["ok"] is True
    assert sent["code"] is not None
    return outcome


async def approve(test: Harness, priya: Principal, run_id: uuid.UUID, action_id: uuid.UUID) -> None:
    decision = ActionDecision.model_validate(
        {
            "action_id": action_id,
            "decision": DecisionKind.APPROVE,
            "preview_sha256": preview_digest(test.company, action_id),
        }
    )
    async with as_user(test.sessions, priya) as session:
        await actions.decide_actions(session, priya, run_id, [decision], deps=test.deps)


def executed_events(company: Database, run_id: uuid.UUID) -> list[dict[str, object]]:
    return [data for _, kind, data in events_of(company, run_id) if kind == "action.executed"]


def assert_one_leave_request(company: Database, run_id: uuid.UUID, action_id: uuid.UUID) -> None:
    assert len(fetch_all(company.owner_url, LEAVE_BY_REF, (f"{run_id}:{action_id}",))) == 1
    ((count,),) = fetch_all(
        company.owner_url,
        "SELECT count(*) FROM audit.audit_log WHERE action = 'leave_request.created' "
        "AND run_id = %s",
        (run_id,),
    )
    assert count == 1
