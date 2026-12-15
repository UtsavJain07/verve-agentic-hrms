"""What every graph runtime keeps, checked on a small graph built for the purpose.

The graph has the assistant's shape in miniature: a first step, a plan that fans out three tasks,
a join, a step that waits for a decision, and a last step. Its steps record what they saw, so the
tests can tell when each ran, how many ran at once, and what had been checkpointed before each
started. Each test runs against every runtime in `RUNTIMES`.
"""

import asyncio
import uuid
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from testkit.copilot import Harness, MemoryCheckpointStore, asker_state, tool_context
from verve.ai.copilot.runtime.base import (
    END,
    Branch,
    Cancelled,
    Edge,
    Finished,
    GraphRuntime,
    GraphSpec,
    Interrupt,
    Interrupted,
    RunHandle,
    Send,
    StepRecord,
)
from verve.ai.copilot.runtime.langgraph import LangGraphRuntime
from verve.ai.copilot.runtime.store import CheckpointStore
from verve.ai.copilot.state import (
    CopilotState,
    Decision,
    DecisionKind,
    Finding,
    NodeName,
    Plan,
    RunOutcome,
    StateUpdate,
    Task,
)
from verve.ai.llm.gateway import Gateway
from verve.ai.tools.base import Specialist
from verve.core.agent_faults import SimulatedCrash
from verve.core.security import Principal, Role

ACTION: Final = uuid.UUID("01890000-0000-7000-8000-000000000001")
TASKS: Final = ("t1", "t2", "t3")
# Long enough for every task of a fan-out to start before the first one ends.
TASK_SECONDS: Final = 0.02

type RuntimeFactory = Callable[[GraphSpec, CheckpointStore, bool], GraphRuntime]

RUNTIMES: Final[dict[str, RuntimeFactory]] = {
    "langgraph": lambda spec, store, frozen: LangGraphRuntime(spec, store, frozen=frozen),
}


@dataclass
class Probe:
    """What the small graph's steps did, and what they are told to do."""

    runtime: GraphRuntime | None = None
    ran: list[str] = field(default_factory=list)
    finished: list[str] = field(default_factory=list)
    saw: dict[str, str] = field(default_factory=dict)
    running: int = 0
    most_at_once: int = 0
    crash_once: set[str] = field(default_factory=set)
    decided: bool = True

    async def enter(self, name: str, run: RunHandle) -> None:
        self.ran.append(name)
        if self.runtime is not None:
            # The last checkpoint when the step starts: the previous step's, if it came first.
            history = await self.runtime.history(run.run_id)
            self.saw.setdefault(name, history[-1].node)


def probe_graph(probe: Probe) -> GraphSpec:
    async def first(state: CopilotState, run: RunHandle, step: StepRecord) -> StateUpdate:
        del state, step
        await probe.enter("first", run)
        return {"summary": "first"}

    async def plan(state: CopilotState, run: RunHandle, step: StepRecord) -> StateUpdate:
        del state, step
        await probe.enter("plan", run)
        tasks = [Task(id=t, specialist=Specialist.TIME, instruction=t) for t in TASKS]
        return {"plan": Plan(tasks=tasks)}

    def fan_out(state: CopilotState) -> Sequence[Send]:
        tasks = state.plan.tasks if state.plan is not None else []
        return [Send(node=NodeName.SPECIALIST, task=task) for task in tasks]

    async def task(
        state: CopilotState, given: Task, run: RunHandle, step: StepRecord
    ) -> StateUpdate:
        del state, step
        await probe.enter(f"task:{given.id}", run)
        probe.running += 1
        probe.most_at_once = max(probe.most_at_once, probe.running)
        try:
            await asyncio.sleep(TASK_SECONDS)
            if given.id in probe.crash_once:
                probe.crash_once.discard(given.id)
                raise SimulatedCrash(f"An injected crash in {given.id}.")
        finally:
            probe.running -= 1
        probe.finished.append(given.id)
        return {"findings": [Finding(task_id=given.id, specialist=given.specialist)]}

    async def join(state: CopilotState, run: RunHandle, step: StepRecord) -> StateUpdate:
        del step
        await probe.enter("join", run)
        return {"summary": f"{state.summary},{len(state.findings)} findings"}

    async def wait(state: CopilotState, run: RunHandle, step: StepRecord) -> StateUpdate:
        del state, step
        await probe.enter("wait", run)
        if not probe.decided:
            raise Interrupt([ACTION])
        return {"decisions": {str(ACTION): Decision(decision=DecisionKind.APPROVE)}}

    async def last(state: CopilotState, run: RunHandle, step: StepRecord) -> StateUpdate:
        del state, step
        await probe.enter("last", run)
        return {"outcome": RunOutcome.EXECUTED}

    return GraphSpec(
        entry=NodeName.LOAD_CONTEXT,
        nodes={
            NodeName.LOAD_CONTEXT: first,
            NodeName.PLAN: plan,
            NodeName.SYNTHESIZE: join,
            NodeName.APPROVAL_GATE: wait,
            NodeName.CONFIRM: last,
        },
        task_nodes={NodeName.SPECIALIST: task},
        edges=(
            Edge(NodeName.LOAD_CONTEXT, NodeName.PLAN),
            Edge(NodeName.SPECIALIST, NodeName.SYNTHESIZE),
            Edge(NodeName.SYNTHESIZE, NodeName.APPROVAL_GATE),
            Edge(NodeName.APPROVAL_GATE, NodeName.CONFIRM),
            Edge(NodeName.CONFIRM, END),
        ),
        branches={NodeName.PLAN: Branch(fan_out, (NodeName.SPECIALIST,))},
    )


@dataclass
class Contract:
    """A runtime on the small graph, with a run to drive."""

    probe: Probe
    store: MemoryCheckpointStore
    make: RuntimeFactory
    principal: Principal = field(
        default_factory=lambda: Principal(uuid.uuid4(), uuid.uuid4(), Role.EMPLOYEE)
    )

    def runtime(self, *, frozen: bool = True) -> GraphRuntime:
        made = self.make(probe_graph(self.probe), self.store, frozen)
        self.probe.runtime = made
        return made

    def handle(self, run_id: uuid.UUID | None = None) -> Harness:
        ctx = tool_context(
            None, self.principal, gateway=Gateway.fake(), run_id=run_id or uuid.uuid4()
        )
        return Harness(ctx, Gateway.fake().ticker)

    def state(self, run: Harness) -> CopilotState:
        return asker_state(self.principal, "a question", run_id=run.run_id)


@pytest.fixture(params=sorted(RUNTIMES))
def contract(request: pytest.FixtureRequest) -> Contract:
    return Contract(Probe(), MemoryCheckpointStore(), RUNTIMES[request.param])


async def test_a_checkpoint_is_written_after_every_step_before_the_next_starts(
    contract: Contract,
) -> None:
    runtime = contract.runtime()
    run = contract.handle()

    outcome = await runtime.start(run, contract.state(run))

    assert isinstance(outcome, Finished)
    assert outcome.state.outcome is RunOutcome.EXECUTED
    assert contract.probe.saw == {
        "first": "input",
        "plan": "load_context",
        "task:t1": "plan",
        "task:t2": "plan",
        "task:t3": "plan",
        "join": "specialist",
        "wait": "synthesize",
        "last": "approval_gate",
    }
    views = await runtime.history(run.run_id)
    assert [view.node for view in views] == [
        "input",
        "load_context",
        "plan",
        "specialist",
        "synthesize",
        "approval_gate",
        "confirm",
    ]
    assert [view.step for view in views] == list(range(len(views)))
    assert views[-1].next == []


async def test_an_interrupted_step_runs_again_from_its_start(contract: Contract) -> None:
    contract.probe.decided = False
    runtime = contract.runtime()
    run = contract.handle()

    first = await runtime.start(run, contract.state(run))
    again = await runtime.resume(run)
    contract.probe.decided = True
    done = await runtime.resume(run)

    assert first == again == Interrupted((ACTION,))
    assert isinstance(done, Finished)
    assert contract.probe.ran.count("wait") == 3
    # Nothing before it ran twice, and what follows it ran once.
    assert contract.probe.ran.count("first") == contract.probe.ran.count("join") == 1
    assert contract.probe.ran.count("last") == 1
    assert str(ACTION) in done.state.decisions


async def test_a_fan_out_runs_one_task_at_a_time_under_the_frozen_clock(
    contract: Contract,
) -> None:
    runtime = contract.runtime(frozen=True)
    run = contract.handle()

    outcome = await runtime.start(run, contract.state(run))

    assert isinstance(outcome, Finished)
    assert contract.probe.most_at_once == 1
    assert [name for name in contract.probe.ran if name.startswith("task:")] == [
        "task:t1",
        "task:t2",
        "task:t3",
    ]
    assert [finding.task_id for finding in outcome.state.findings] == list(TASKS)


async def test_a_fan_out_runs_its_tasks_at_once_otherwise(contract: Contract) -> None:
    runtime = contract.runtime(frozen=False)
    run = contract.handle()

    outcome = await runtime.start(run, contract.state(run))

    assert isinstance(outcome, Finished)
    assert contract.probe.most_at_once == len(TASKS)
    assert [finding.task_id for finding in outcome.state.findings] == list(TASKS)


async def test_a_resumed_fan_out_runs_only_the_unfinished_tasks(contract: Contract) -> None:
    contract.probe.crash_once = {"t2"}
    runtime = contract.runtime(frozen=True)
    run = contract.handle()

    with pytest.raises(SimulatedCrash):
        await runtime.start(run, contract.state(run))
    outcome = await runtime.resume(run)

    assert isinstance(outcome, Finished)
    # t1 finished before the crash and is not run again; t2 crashed, and t3 had not finished.
    assert contract.probe.ran.count("task:t1") == 1
    assert contract.probe.finished == list(TASKS)
    assert [finding.task_id for finding in outcome.state.findings] == list(TASKS)
    assert outcome.state.summary == "first,3 findings"


@pytest.mark.parametrize("after", [NodeName.LOAD_CONTEXT, NodeName.PLAN])
async def test_the_cancel_flag_is_read_between_steps(contract: Contract, after: NodeName) -> None:
    runtime = contract.runtime()
    run = contract.handle()
    run.cancel_after = after

    outcome = await runtime.start(run, contract.state(run))

    assert isinstance(outcome, Cancelled)
    assert outcome.state.run_id == run.run_id
    assert contract.probe.ran == (
        ["first"] if after is NodeName.LOAD_CONTEXT else ["first", "plan"]
    )


def typed_payloads(value: Any) -> Iterator[str]:
    """Yield the type tag of every serialised value held under `value`."""
    if isinstance(value, tuple) and len(value) == 2 and isinstance(value[1], bytes):
        yield str(value[0])
        return
    items = value.values() if isinstance(value, dict) else value
    if isinstance(value, dict | list | tuple):
        for item in items:
            yield from typed_payloads(item)


async def test_the_state_is_kept_as_json_never_pickled(contract: Contract) -> None:
    contract.probe.decided = False
    runtime = contract.runtime()
    run = contract.handle()

    await runtime.start(run, contract.state(run))

    saver = contract.store.saver
    assert isinstance(saver, InMemorySaver)
    kept = [*typed_payloads(dict(saver.storage)), *typed_payloads(dict(saver.blobs))]
    kept += typed_payloads(dict(saver.writes))
    assert kept
    assert set(kept) <= {"msgpack", "json", "null", "empty"}


async def test_a_fork_runs_on_from_its_checkpoint_as_a_sandbox(contract: Contract) -> None:
    runtime = contract.runtime()
    run = contract.handle()
    await runtime.start(run, contract.state(run))
    planned = next(view for view in await runtime.history(run.run_id) if view.node == "plan")
    contract.probe.ran.clear()

    copy = contract.handle()
    await runtime.fork(run.run_id, planned.id, copy.run_id)
    outcome = await runtime.resume(copy)

    assert isinstance(outcome, Finished)
    assert outcome.state.sandbox
    assert outcome.state.run_id == copy.run_id
    assert contract.probe.ran == ["task:t1", "task:t2", "task:t3", "join", "wait", "last"]
    # The original run is untouched.
    assert len(await runtime.history(run.run_id)) == len(await runtime.history(copy.run_id)) + 2


async def test_a_fork_from_the_first_listed_checkpoint_runs_from_the_entry(
    contract: Contract,
) -> None:
    runtime = contract.runtime()
    run = contract.handle()
    await runtime.start(run, contract.state(run))
    first = (await runtime.history(run.run_id))[0]
    contract.probe.ran.clear()

    copy = contract.handle()
    await runtime.fork(run.run_id, first.id, copy.run_id)
    outcome = await runtime.resume(copy)

    assert first.node == "input"
    assert isinstance(outcome, Finished)
    assert outcome.state.sandbox
    assert outcome.state.run_id == copy.run_id
    assert contract.probe.ran[0] == "first"
