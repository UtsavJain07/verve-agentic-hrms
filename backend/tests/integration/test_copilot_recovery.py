"""Leases, heartbeats and recovery: a run held by a process that died is found and resumed.

A process holds each run it executes by a lease 30 seconds ahead in real time (`lease_clock`,
moved by hand here), renewed by its heartbeat. Recovery takes only `running` runs whose lease
expired, never another process's live one; two supervisors on one database never execute the
same run; an interrupted run resumes from its last checkpoint without running its finished steps
again.
"""

import asyncio
import uuid
from datetime import timedelta
from typing import Any, Final

import pytest

from testkit.copilot_runs import (
    TODAY,
    Script,
    as_user,
    ask,
    copilot_on,
    events_of,
    expire_leases,
    status_of,
    types_of,
    until_status,
)
from testkit.databases import Database, fetch_all
from testkit.rls import persona_principals
from verve.ai.copilot import runs
from verve.ai.copilot.models import RunStatus
from verve.core.agent_faults import SimulatedCrash
from verve.core.clock import FrozenClock
from verve.modules.identity.schemas import Persona

RUNS_AT_ONCE: Final = 50
# Slow enough that one supervisor cannot finish every run before the other's next claim (1 s).
SLOW: Final = Script(sentences=2, sentence_pause=0.25)
LEASE_OF: Final = "SELECT owner_id, lease_expires_at FROM ai.agent_runs WHERE id = %s"


def lease_of(company: Database, run_id: uuid.UUID) -> tuple[Any, Any]:
    ((owner, expires),) = fetch_all(company.owner_url, LEASE_OF, (run_id,))
    return owner, expires


async def test_a_heartbeat_moves_the_leases_of_the_runs_it_holds(company: Database) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    leases = FrozenClock(TODAY)
    async with copilot_on(company, lease_clock=leases, owner="api:a:1:00000001") as test:
        first = await ask(test.sessions, priya, "One")
        second = await ask(test.sessions, priya, "Two")
        claimed = await runs.claim_runs(test.deps, "api:a:1:00000001", limit=5)
        _, granted = lease_of(company, first)
        leases.advance(timedelta(seconds=10))

        held = await runs.heartbeat(test.deps, "api:a:1:00000001", [first, second])
        stranger = await runs.heartbeat(test.deps, "api:b:2:00000002", [first])

    assert claimed == sorted([first, second])
    assert held == {first: False, second: False}
    assert stranger == {}
    owner, renewed = lease_of(company, first)
    assert owner == "api:a:1:00000001"
    assert renewed - granted >= timedelta(seconds=10)
    assert status_of(company, first) is RunStatus.RUNNING


async def test_recovery_takes_only_runs_whose_lease_expired(company: Database) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    leases = FrozenClock(TODAY)
    async with copilot_on(company, lease_clock=leases) as test:
        dead = await ask(test.sessions, priya, "Held by a process that died")
        await runs.claim_runs(test.deps, "api:dead:1:00000001", limit=1)
        leases.advance(timedelta(seconds=20))
        live = await ask(test.sessions, priya, "Held by a live process")
        await runs.claim_runs(test.deps, "api:live:2:00000002", limit=1)
        leases.advance(timedelta(seconds=15))

        recovered = await runs.recover_expired(test.sessions, leases)
        again = await runs.recover_expired(test.sessions, leases)

    assert (recovered, again) == (1, 0)
    assert status_of(company, dead) is RunStatus.INTERRUPTED
    assert lease_of(company, dead) == (None, None)
    assert status_of(company, live) is RunStatus.RUNNING
    assert lease_of(company, live)[0] == "api:live:2:00000002"
    last = events_of(company, dead)[-1]
    assert last[1:] == ("run.interrupted", {"reason": "lease_expired", "resumable": True})
    assert fetch_all(
        company.owner_url,
        "SELECT channel FROM audit.audit_log WHERE action = 'agent_run.interrupted' "
        "AND entity_id = %s",
        (dead,),
    ) == [("system",)]


async def test_leases_read_real_time_not_the_frozen_business_clock(company: Database) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    business = FrozenClock(TODAY)
    leases = FrozenClock(TODAY)
    async with copilot_on(company, clock=business, lease_clock=leases) as test:
        run_id = await ask(test.sessions, priya)
        await runs.claim_runs(test.deps, "api:a:1:00000001", limit=1)
        business.advance(timedelta(hours=1))
        assert await runs.recover_expired(test.sessions, leases) == 0
        leases.advance(timedelta(seconds=31))
        assert await runs.recover_expired(test.sessions, leases) == 1

    assert status_of(company, run_id) is RunStatus.INTERRUPTED


async def test_an_interrupted_run_resumes_from_its_last_checkpoint(company: Database) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    leases = FrozenClock(TODAY)
    async with copilot_on(
        company, lease_clock=leases, faults="crash_in_node:respond_direct"
    ) as dying:
        run_id = await ask(dying.sessions, priya)
        with pytest.raises(SimulatedCrash):
            await runs.execute_turn(dying.deps, run_id)
    assert status_of(company, run_id) is RunStatus.RUNNING

    async with copilot_on(company, lease_clock=leases, owner="api:b:2:00000002") as test:
        expire_leases(test)
        assert await runs.recover_expired(test.sessions, leases) == 1
        async with as_user(test.sessions, priya) as session:
            resumed = await runs.resume_run(session, priya, run_id)
        with pytest.raises(runs.RunNotInterrupted):
            async with as_user(test.sessions, priya) as session:
                await runs.resume_run(session, priya, run_id)
        await runs.execute_turn(test.deps, run_id)

        steps = test.runtime.steps_of(run_id)

    assert resumed.status is RunStatus.QUEUED
    assert status_of(company, run_id) is RunStatus.COMPLETED
    # Only the step that crashed runs again, and those after it.
    assert steps == {"respond_direct": 1, "verify": 1}
    started = [data for _, kind, data in events_of(company, run_id) if kind == "run.started"]
    assert [data["resumed"] for data in started] == [False, True]
    assert fetch_all(
        company.owner_url,
        "SELECT count(*) FROM audit.audit_log WHERE action = 'agent_run.resumed' "
        "AND entity_id = %s",
        (run_id,),
    ) == [(1,)]


async def test_two_supervisors_never_execute_the_same_run(company: Database) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    async with (
        copilot_on(company, script=SLOW, max_active_runs=4, owner="api:a:1:00000001") as first,
        copilot_on(company, script=SLOW, max_active_runs=4, owner="api:b:2:00000002") as second,
    ):
        run_ids = [
            await ask(first.sessions, priya, f"Question {number}") for number in range(RUNS_AT_ONCE)
        ]
        await first.copilot.supervisor.start()
        await second.copilot.supervisor.start()
        first.copilot.supervisor.nudge()
        second.copilot.supervisor.nudge()
        for run_id in run_ids:
            await until_status(company, run_id, RunStatus.COMPLETED, seconds=120)
        starts = first.runtime.started + second.runtime.started

    assert all(starts[run_id] == 1 for run_id in run_ids)
    assert sum(starts.values()) == RUNS_AT_ONCE
    assert first.runtime.started
    assert second.runtime.started
    for run_id in run_ids:
        assert types_of(company, run_id).count("run.started") == 1


async def test_a_process_killed_mid_run_leaves_it_for_another_to_recover(
    company: Database,
) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    leases = FrozenClock(TODAY)
    hold, answering = asyncio.Event(), asyncio.Event()
    script = Script(hold=hold, answering=answering)
    async with copilot_on(company, script=script, lease_clock=leases) as dying:
        run_id = await ask(dying.sessions, priya)
        await dying.copilot.supervisor.start()
        dying.copilot.supervisor.nudge()
        await asyncio.wait_for(answering.wait(), 30)
        # The process dies: its tasks stop where they are, and its lease stays as it was.
        await dying.copilot.supervisor.stop()
    assert status_of(company, run_id) is RunStatus.RUNNING

    async with copilot_on(company, lease_clock=leases, owner="api:b:2:00000002") as test:
        assert await runs.recover_expired(test.sessions, leases) == 0
        expire_leases(test)
        assert await runs.recover_expired(test.sessions, leases) == 1
        async with as_user(test.sessions, priya) as session:
            await runs.resume_run(session, priya, run_id)
        await test.copilot.supervisor.start()
        test.copilot.supervisor.nudge()
        await until_status(company, run_id, RunStatus.COMPLETED)

    kinds = types_of(company, run_id)
    assert kinds.count("run.interrupted") == 1
    assert kinds[-1] == "run.completed"
