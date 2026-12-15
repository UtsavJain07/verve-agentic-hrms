"""Proposals nobody decided expire after a day: never executed, and their run ends `expired`.

`expire_actions` (the `verve.agent_expire` job) ends every run whose proposals are overdue: the
actions and their approvals expire, the run completes with the outcome `expired` and says so on
its stream. A decision that arrives late expires the run on the spot instead.
"""

import uuid
from datetime import timedelta
from typing import Final

import pytest

from testkit.copilot_runs import (
    CASUAL,
    TODAY,
    Harness,
    Script,
    actions_of,
    as_user,
    ask,
    copilot_on,
    events_of,
    status_of,
)
from testkit.databases import Database, fetch_all
from testkit.rls import persona_principals
from verve.ai.copilot import actions, runs
from verve.ai.copilot.models import ActionStatus, RunStatus
from verve.ai.copilot.schemas import ActionDecision
from verve.core.clock import FrozenClock
from verve.core.context import system_context
from verve.core.db import transaction
from verve.modules.identity.schemas import Persona

LEAVE_SCRIPT: Final = Script(writes=[("request_leave", CASUAL)])
DAY: Final = timedelta(hours=24)


async def waiting_run(test: Harness) -> tuple[uuid.UUID, uuid.UUID]:
    priya = persona_principals(test.company.owner_url)[Persona.PRIYA]
    run_id = await ask(test.sessions, priya)
    await runs.execute_turn(test.deps, run_id)
    ((action_id, _),) = actions_of(test.company, run_id)
    return run_id, action_id


async def expire(test: Harness, after: timedelta) -> int:
    async with transaction(test.sessions, system_context("tests")) as session:
        return await actions.expire_actions(session, test.deps.clock.now() + after)


async def test_nothing_expires_within_a_day(company: Database) -> None:
    async with copilot_on(company, script=LEAVE_SCRIPT) as test:
        run_id, action_id = await waiting_run(test)
        expired = await expire(test, DAY - timedelta(minutes=1))

    assert expired == 0
    assert status_of(company, run_id) is RunStatus.WAITING_APPROVAL
    assert actions_of(company, run_id) == [(action_id, ActionStatus.PROPOSED)]


async def test_an_overdue_proposal_expires_and_its_run_ends_expired(company: Database) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    async with copilot_on(company, script=LEAVE_SCRIPT) as test:
        run_id, action_id = await waiting_run(test)
        expired = await expire(test, DAY + timedelta(minutes=1))
        again = await expire(test, DAY + timedelta(minutes=2))
        with pytest.raises(runs.RunNotInterrupted):
            async with as_user(test.sessions, priya) as session:
                await runs.resume_run(session, priya, run_id)

    assert (expired, again) == (1, 0)
    assert actions_of(company, run_id) == [(action_id, ActionStatus.EXPIRED)]
    assert status_of(company, run_id) is RunStatus.COMPLETED
    ((outcome,),) = fetch_all(
        company.owner_url, "SELECT outcome FROM ai.agent_runs WHERE id = %s", (run_id,)
    )
    assert outcome == "expired"
    assert fetch_all(
        company.owner_url, "SELECT status FROM app.approvals WHERE subject_id = %s", (action_id,)
    ) == [("expired",)]
    last = events_of(company, run_id)[-1]
    assert (last[1], last[2]["outcome"]) == ("run.completed", "expired")
    assert fetch_all(
        company.owner_url,
        "SELECT count(*) FROM audit.audit_log WHERE action = 'agent_action.expired' "
        "AND entity_id = %s",
        (action_id,),
    ) == [(1,)]
    assert fetch_all(
        company.owner_url,
        "SELECT count(*) FROM app.leave_requests WHERE agent_action_ref = %s",
        (f"{run_id}:{action_id}",),
    ) == [(0,)]


async def test_a_late_decision_expires_the_run_on_the_spot(company: Database) -> None:
    clock = FrozenClock(TODAY)
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    async with copilot_on(company, script=LEAVE_SCRIPT, clock=clock) as test:
        run_id, action_id = await waiting_run(test)
        ((digest,),) = fetch_all(
            company.owner_url,
            "SELECT preview_sha256 FROM ai.agent_actions WHERE id = %s",
            (action_id,),
        )
        clock.advance(DAY + timedelta(minutes=1))
        late = ActionDecision.model_validate(
            {"action_id": action_id, "decision": "approve", "preview_sha256": digest}
        )
        with pytest.raises(actions.RunNotWaiting):
            async with as_user(test.sessions, priya) as session:
                await actions.decide_actions(session, priya, run_id, [late], deps=test.deps)

    assert actions_of(company, run_id) == [(action_id, ActionStatus.EXPIRED)]
    assert status_of(company, run_id) is RunStatus.COMPLETED
