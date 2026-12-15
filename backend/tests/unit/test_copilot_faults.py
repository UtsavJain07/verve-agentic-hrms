"""Faults injected into a run's steps, and the events every step is wrapped in.

A run's handle wraps each step in `node.started` and `node.completed` (with the step's time on the
ticker, its model calls, its outcome and whether it was cached) and acts out the faults injected
for the step: a crash right after the step starts, or a wait before it runs. The handle's tool
context carries the same faults, for a crash after an action's commit. Here the event log is kept
in memory and the ticker moves only by itself, when every task waits on it.
"""

import random
import uuid
from datetime import UTC, date, datetime
from typing import Any, Final, cast

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from testkit.ai import ManualTicker
from verve.ai.copilot.events import EventLog
from verve.ai.copilot.faults import NO_AGENT_FAULTS, SimulatedCrash, parse_agent_faults
from verve.ai.copilot.models import RunEventType
from verve.ai.copilot.runs import ClaimedRun, CopilotDeps, TurnHandle
from verve.ai.copilot.runtime.base import GraphRuntime, ModelCall
from verve.ai.copilot.runtime.store import NullCheckpointStore
from verve.ai.copilot.schemas import RunEvent
from verve.ai.copilot.state import NodeName
from verve.ai.llm import Gateway
from verve.ai.llm.types import Purpose
from verve.core.agent_faults import AgentFaults
from verve.core.clock import FrozenClock
from verve.core.ids import IdFactory
from verve.core.payroll_rules import load_payroll_rules
from verve.core.security import Principal, Role

TODAY: Final = date(2026, 10, 26)
ASKER: Final = Principal(uuid.uuid4(), uuid.uuid4(), Role.EMPLOYEE)
ROUTE_CALL: Final = ModelCall(
    purpose=Purpose.ROUTE,
    model="fake/route",
    prompt_id="copilot.route",
    prompt_version=1,
    tokens_in=120,
    tokens_out=30,
    ms=4,
)


async def test_a_step_is_wrapped_in_its_events_with_its_calls_and_time() -> None:
    handle, ticker, log = turn(NO_AGENT_FAULTS)

    async with handle.node(NodeName.ROUTE) as step:
        assert step is not None
        await ticker.sleep(1.5)
        step.calls.append(ROUTE_CALL)
        step.outcome = "single"

    started, completed = await events(log, handle)
    assert started.type == RunEventType.NODE_STARTED
    assert dump(started) == {"node": "route", "task_id": None, "specialist": None}
    assert completed.type == RunEventType.NODE_COMPLETED
    done = dump(completed)
    assert (done["node"], done["ms"], done["outcome"], done["cached"]) == (
        "route",
        1500,
        "single",
        False,
    )
    assert [call["purpose"] for call in done["calls"]] == ["route"]
    assert done["calls"][0]["tokens_in"] == ROUTE_CALL.tokens_in
    assert (handle.spend.calls, handle.spend.tokens_in) == (1, 120)


async def test_a_crash_injected_in_a_step_ends_the_run_after_the_step_starts() -> None:
    handle, _, log = turn(parse_agent_faults("crash_in_node:route"))

    with pytest.raises(SimulatedCrash):
        async with handle.node(NodeName.ROUTE):
            pytest.fail("the step runs no further than its start")

    (started,) = await events(log, handle)
    assert started.type == RunEventType.NODE_STARTED
    async with handle.node(NodeName.PLAN):
        pass
    assert len(await events(log, handle)) == 3


async def test_a_slow_step_waits_on_the_ticker_before_it_runs() -> None:
    handle, ticker, log = turn(parse_agent_faults("slow_node:plan:2"))

    async with handle.node(NodeName.PLAN):
        assert ticker.monotonic() == 2.0

    _, completed = await events(log, handle)
    # The wait is the fault's, not the step's.
    assert dump(completed)["ms"] == 0


def test_the_runs_tools_carry_its_faults() -> None:
    faults = parse_agent_faults("crash_after_commit:request_leave")
    handle, _, _ = turn(faults)

    assert handle.tools.faults is faults
    assert handle.tools.faults.crashes_after_commit("request_leave")
    assert not handle.tools.faults.crashes_after_commit("cancel_leave_request")
    assert handle.tools.run_id == handle.run_id


def test_cancelling_and_losing_a_run_stop_it_at_its_next_step() -> None:
    cancelled, _, _ = turn(NO_AGENT_FAULTS)
    lost, _, _ = turn(NO_AGENT_FAULTS)

    cancelled.cancel()
    lost.lose()

    assert cancelled.cancel_requested()
    assert not cancelled.lost
    assert lost.cancel_requested()
    assert lost.lost


def turn(faults: AgentFaults) -> tuple[TurnHandle, ManualTicker, EventLog]:
    """A run's handle on an in-memory log, with `faults` injected."""
    ticker = ManualTicker(datetime(2026, 10, 26, 4, 30, tzinfo=UTC))
    clock = FrozenClock(TODAY)
    log = EventLog(clock)
    deps = CopilotDeps(
        sessions=cast(async_sessionmaker[AsyncSession], None),
        gateway=Gateway.fake(ticker=ticker),
        clock=clock,
        ids=IdFactory(clock, random.Random(3), "faults"),
        ticker=ticker,
        lease_clock=FrozenClock(TODAY),
        rules=load_payroll_rules(None),
        events=log,
        runtime=cast(GraphRuntime, None),
        store=NullCheckpointStore(),
        faults=faults,
    )
    run = ClaimedRun(
        run_id=uuid.uuid4(),
        thread_id=uuid.uuid4(),
        principal=ASKER,
        display_name="Asha Rao",
        message="Hello",
        today=TODAY,
        page=None,
        summary="",
        last_turn=None,
        usage={},
        budget={},
        active_ms=0,
        sandbox=None,
    )
    return TurnHandle(deps, run, owner_id="api:test:1:0a1b2c3d"), ticker, log


async def events(log: EventLog, handle: TurnHandle) -> list[RunEvent]:
    return await log.read_after(cast(AsyncSession, None), handle.run_id, 0, viewer=ASKER)


def dump(event: RunEvent) -> dict[str, Any]:
    return event.model_dump(mode="json", exclude={"type", "seq", "ts"})
