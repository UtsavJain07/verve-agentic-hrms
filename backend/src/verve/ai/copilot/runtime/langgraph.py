"""The graph runtime on LangGraph: a `StateGraph` built from the graph's spec, run by its engine.

The state travels through LangGraph as JSON: `GraphState` has one key per `CopilotState` field,
each holding that field's JSON form, with reducers for the two merged fields (`findings` by task,
`usage` adding what each step spent; `state.merge_findings` and `state.merge_usage`). A node
reads the state through `CopilotState`, and its update goes back through `state.json_update`, so
every value LangGraph holds is a dict, a list, a string, a number, a boolean or null. The
checkpointer's serializer (LangGraph's `JsonPlusSerializer`, whose pickle fallback is off by
default) writes such values as msgpack; LangGraph's own bookkeeping (`Send`, interrupts) uses its
msgpack extension types. Nothing is ever pickled.

- Each node of the spec runs inside `RunHandle.node` (its events and injected faults), after the
  cancel flag is read; the step's `StepRecord` gives the usage the update adds.
- A branch picks the next node or fans out with `Send`: each task runs as its own LangGraph task
  with `{"state", "task"}` as input and returns only its finding and usage. Fan-out tasks run one
  at a time under the frozen clock (`max_concurrency` 1, so recordings replay in order) and up to
  3 at once otherwise. A finished task's writes are saved as it ends, so a resumed fan-out re-runs
  only the others.
- `approval_gate`'s `Interrupt` becomes LangGraph's `interrupt({"proposal_ids": [...]})`; resuming
  sends `Command(resume=...)` and the node runs again from its start.
- Checkpoints are written after every step, before the next starts (`durability="sync"`), through
  the store's saver with `thread_id` = the run's id. Without a saver, a run gets a saver of its own
  for its lifetime: it runs and pauses as usual, but cannot resume after it returns.
- `history` reads `aget_state_history`; `fork` copies a checkpoint's values to a new thread with
  `aupdate_state`, as the node that wrote them, so the copy goes on where the original went next.
"""

import uuid
from collections.abc import Awaitable, Callable, Sequence
from contextlib import AbstractContextManager
from datetime import datetime
from typing import Annotated, Any, Final, Protocol, TypedDict, cast

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END as GRAPH_END
from langgraph.graph import START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command, Send, StateSnapshot, interrupt

from verve.ai.copilot import budgets
from verve.ai.copilot.nodes.common import budget_usage
from verve.ai.copilot.runtime import base
from verve.ai.copilot.runtime.base import (
    Cancelled,
    CheckpointView,
    Finished,
    GraphSpec,
    Interrupted,
    NodeFunction,
    Outcome,
    RunHandle,
    StepRecord,
    TaskNodeFunction,
)
from verve.ai.copilot.runtime.store import CheckpointStore
from verve.ai.copilot.state import (
    CopilotState,
    NodeName,
    StateUpdate,
    Task,
    json_update,
    merge_findings,
    merge_usage,
)
from verve.ai.tracing import SpanHandle, span
from verve.core.errors import NotFound

# Fan-out tasks run one at a time while the clock is frozen, so recordings replay in order.
FROZEN_CONCURRENCY: Final = 1
MAX_CONCURRENCY: Final = 3
# Enough supersteps for the longest path, with room to spare.
RECURSION_LIMIT: Final = 40
RESUMED: Final = {"resumed": True}
INPUT_NODE: Final = "input"
START_NODE: Final = "__start__"


class GraphState(TypedDict, total=False):
    """What LangGraph carries between nodes: each `CopilotState` field as JSON."""

    run_id: str
    thread_id: str
    user: dict[str, Any]
    today: str
    page: dict[str, Any] | None
    message: str
    summary: str
    last_turn: dict[str, Any] | None
    calendar: str
    guard: dict[str, Any] | None
    route: dict[str, Any] | None
    degraded: str | None
    plan: dict[str, Any] | None
    dropped_tasks: list[dict[str, Any]]
    findings: Annotated[list[dict[str, Any]], merge_findings]
    sources: list[dict[str, Any]]
    answer: list[dict[str, Any]]
    verdicts: list[dict[str, Any]]
    regenerated: bool
    proposals: list[dict[str, Any]]
    decisions: dict[str, dict[str, Any]]
    results: list[dict[str, Any]]
    usage: Annotated[dict[str, Any], merge_usage]
    outcome: str | None
    notices: list[dict[str, Any]]
    sandbox: bool


class TaskInput(TypedDict):
    """What a fan-out task is given: the state as it was when the plan fanned out, and its task."""

    state: dict[str, Any]
    task: dict[str, Any]


type _Compiled = CompiledStateGraph[GraphState, None, GraphState, GraphState]


class _Step(Protocol):
    # LangGraph passes a node its input as `state`, so the parameter keeps that name.
    def __call__(self, state: GraphState) -> Awaitable[dict[str, Any]]: ...


class _TaskStep(Protocol):
    def __call__(self, state: TaskInput) -> Awaitable[dict[str, Any]]: ...


class _CancelRequested(Exception):
    """Stops the graph between two steps; the run ends `Cancelled`."""

    def __init__(self, state: CopilotState) -> None:
        super().__init__("The run was cancelled.")
        self.state = state


class LangGraphRuntime:
    """Runs the graph's spec on LangGraph.

    Args:
        spec: The graph.
        store: Where checkpoints are kept (its saver; the store is open).
        frozen: Whether the clock is frozen: fan-out tasks then run one at a time.
    """

    def __init__(self, spec: GraphSpec, store: CheckpointStore, *, frozen: bool) -> None:
        self._spec = spec
        self._store = store
        self.max_concurrency = FROZEN_CONCURRENCY if frozen else MAX_CONCURRENCY

    async def start(self, run: RunHandle, state: CopilotState) -> Outcome:
        """Run a new run from its first step to its next stop."""
        graph = self._compile(run, self._store.saver or InMemorySaver())
        return await self._invoke(graph, run, cast(GraphState, state.model_dump(mode="json")))

    async def resume(self, run: RunHandle) -> Outcome:
        """Run an interrupted or stopped run on from its last checkpoint.

        A run waiting for decisions resumes `approval_gate`, which reads them again; a run that
        stopped mid-step (a crash, a lost lease) re-runs the steps its checkpoint has still to
        run, and in a fan-out only the unfinished tasks.

        Raises:
            NotFound: If the run has no checkpoint.
        """
        graph = self._compile(run, self._saver())
        snapshot = await graph.aget_state(self._config(run.run_id))
        if not snapshot.values:
            raise NotFound("The run has no checkpoint to resume from.")
        budgets.restore(run.budget, CopilotState.model_validate(snapshot.values).usage)
        waiting = any(task.interrupts for task in snapshot.tasks)
        return await self._invoke(graph, run, Command(resume=RESUMED) if waiting else None)

    async def history(self, run_id: uuid.UUID) -> list[CheckpointView]:
        """Return the run's checkpoints, oldest first, each with the step that wrote it."""
        saver = self._store.saver
        if saver is None:
            return await self._store.history(run_id)
        graph = self._compile(None, saver)
        snapshots = [s async for s in graph.aget_state_history(self._config(run_id))]
        return checkpoint_views(list(reversed(snapshots)))

    async def fork(self, run_id: uuid.UUID, checkpoint_id: str, new_run_id: uuid.UUID) -> None:
        """Copy one of a run's checkpoints to a new run, which then runs on from it.

        The copy is the new run's sandbox: its `run_id` is the new run's and `sandbox` is set.

        Raises:
            NotFound: If the run has no such checkpoint.
        """
        graph = self._compile(None, self._saver())
        snapshots = [s async for s in graph.aget_state_history(self._config(run_id))]
        ordered = list(reversed(snapshots))
        found = next((i for i, s in enumerate(ordered) if _checkpoint_id(s) == checkpoint_id), None)
        if found is None or _step_of(ordered[found]) < 0:
            raise NotFound("The run has no such checkpoint.")
        source = ordered[found]
        values = {**source.values, "run_id": str(new_run_id), "sandbox": True}
        writer = START_NODE if found == 0 else _writer(ordered[found - 1], self._spec)
        await graph.aupdate_state(self._config(new_run_id), values, as_node=writer)

    def _saver(self) -> BaseCheckpointSaver[str]:
        saver = self._store.saver
        if saver is None:
            raise NotFound("Checkpoints are not kept, so no run can resume or be replayed.")
        return saver

    def _config(self, run_id: uuid.UUID) -> RunnableConfig:
        return {
            "configurable": {"thread_id": str(run_id)},
            "max_concurrency": self.max_concurrency,
            "recursion_limit": RECURSION_LIMIT,
        }

    async def _invoke(
        self, graph: _Compiled, run: RunHandle, payload: GraphState | Command[Any] | None
    ) -> Outcome:
        try:
            result = await graph.ainvoke(
                payload, self._config(run.run_id), durability="sync", version="v2"
            )
        except _CancelRequested as stop:
            return Cancelled(stop.state)
        if result.interrupts:
            ids = [uuid.UUID(str(i)) for i in result.interrupts[0].value["proposal_ids"]]
            return Interrupted(tuple(ids))
        return Finished(CopilotState.model_validate(result.value))

    def _compile(self, run: RunHandle | None, saver: BaseCheckpointSaver[str]) -> _Compiled:
        builder: StateGraph[GraphState, None, GraphState, GraphState] = StateGraph(GraphState)
        for name, function in self._spec.nodes.items():
            builder.add_node(name.value, _step(name, function, run))
        for name, task_function in self._spec.task_nodes.items():
            builder.add_node(name.value, _task_step(name, task_function, run))
        builder.add_edge(START, self._spec.entry.value)
        for edge in self._spec.edges:
            builder.add_edge(edge.source.value, _target(edge.target))
        for source, branch in self._spec.branches.items():
            builder.add_conditional_edges(
                source.value, _decider(branch), [_target(t) for t in branch.targets]
            )
        return builder.compile(checkpointer=saver)


def _step(name: NodeName, function: NodeFunction, run: RunHandle | None) -> _Step:
    async def step(state: GraphState) -> dict[str, Any]:
        handle = _handle(run)
        current = CopilotState.model_validate(state)
        if handle.cancel_requested():
            raise _CancelRequested(current)
        waiting: base.Interrupt | None = None
        with _node_span(name, handle) as traced:
            async with handle.node(name) as entered:
                record = _record(entered)
                try:
                    update = await function(current, handle, record)
                except base.Interrupt as pause:
                    waiting, update = pause, {}
            _traced_outcome(traced, record)
        if waiting is not None:
            _wait_for_decisions(waiting)
        return _with_usage(update, record, handle)

    return step


def _task_step(name: NodeName, function: TaskNodeFunction, run: RunHandle | None) -> _TaskStep:
    async def step(state: TaskInput) -> dict[str, Any]:
        handle = _handle(run)
        if handle.cancel_requested():
            # A task not started yet does nothing; the run stops at the next step. (Raising here
            # would leave the fan-out's other tasks never awaited.)
            return {}
        current = CopilotState.model_validate(state["state"])
        task = Task.model_validate(state["task"])
        with _node_span(name, handle, task.specialist) as traced:
            async with handle.node(name, task_id=task.id, specialist=task.specialist) as entered:
                record = _record(entered)
                update = await function(current, task, handle, record)
            _traced_outcome(traced, record)
        return _with_usage(update, record, handle)

    return step


def _node_span(
    name: NodeName, run: RunHandle, specialist: str | None = None
) -> AbstractContextManager[SpanHandle]:
    """The `copilot.node` span around one step: the node, its run and its specialist."""
    attributes = {"verve.node": str(name), "verve.run_id": str(run.run_id)}
    if specialist is not None:
        attributes["verve.specialist"] = str(specialist)
    return span("copilot.node", **attributes)


def _traced_outcome(traced: SpanHandle, record: StepRecord) -> None:
    # What the step decided, in a word, is its span's status; a step deciding nothing has none.
    if record.outcome is not None:
        traced.set(**{"verve.status": record.outcome})


def _decider(branch: base.Branch) -> Callable[[GraphState], str | list[Send]]:
    def decide(values: GraphState) -> str | list[Send]:
        current = CopilotState.model_validate(values)
        picked = branch.decide(current)
        if isinstance(picked, str):
            if picked not in branch.targets:
                raise ValueError(f"The branch picked {picked}, which it does not lead to.")
            return _target(picked)
        state = current.model_dump(mode="json")
        return [
            Send(send.node.value, {"state": state, "task": send.task.model_dump(mode="json")})
            for send in picked
        ]

    return decide


def _wait_for_decisions(waiting: base.Interrupt) -> None:
    """Pause the run with the proposals' ids.

    On a resume LangGraph answers this node's first `interrupt` with the resume value; a node
    that is still waiting asks again, and its second `interrupt` pauses the run anew.
    """
    payload = {"proposal_ids": [str(action_id) for action_id in waiting.proposal_ids]}
    while True:
        interrupt(payload)


def _with_usage(update: StateUpdate, record: StepRecord, run: RunHandle) -> dict[str, Any]:
    changes = json_update({key: value for key, value in update.items() if key != "usage"})
    changes["usage"] = {**record.usage(), **budget_usage(run)}
    return changes


def _record(entered: StepRecord | None) -> StepRecord:
    # A handle that yields no record still gets one, so every node can fill its own.
    return entered or StepRecord()


def _handle(run: RunHandle | None) -> RunHandle:
    if run is None:
        raise RuntimeError("A graph compiled to read checkpoints runs no step.")
    return run


def _target(name: str) -> str:
    return GRAPH_END if name == base.END else name


def checkpoint_views(snapshots: Sequence[StateSnapshot]) -> list[CheckpointView]:
    """Return checkpoints oldest first, each named by the step that wrote it.

    LangGraph's first checkpoint holds the input before it is applied (step -1, no values), so it
    is left out; the next is the run's input, and every later one was written by the steps the
    one before it had next (several for a fan-out).
    """
    views: list[CheckpointView] = []
    for before, snapshot in zip([None, *snapshots], snapshots, strict=False):
        step = _step_of(snapshot)
        if step < 0:
            continue
        ran = () if before is None else before.next
        writer = INPUT_NODE if not ran or START_NODE in ran else ",".join(dict.fromkeys(ran))
        views.append(
            CheckpointView(
                id=_checkpoint_id(snapshot),
                step=step,
                node=writer,
                next=list(snapshot.next),
                at=datetime.fromisoformat(snapshot.created_at or "1970-01-01T00:00:00+00:00"),
            )
        )
    return views


def _step_of(snapshot: StateSnapshot) -> int:
    return int((snapshot.metadata or {}).get("step", 0))


def _checkpoint_id(snapshot: StateSnapshot) -> str:
    return str(snapshot.config["configurable"]["checkpoint_id"])


def _writer(before: StateSnapshot, spec: GraphSpec) -> str:
    """Return the node that wrote the checkpoint after `before`: the first it had next.

    The input checkpoint has only LangGraph's own `__start__` next, which is not a step of the
    graph, so a copy of the checkpoint after it is written as `__start__` and goes on at the entry.
    """
    steps = {node.value for node in (*spec.nodes, *spec.task_nodes)}
    names = [name for name in before.next if name in steps]
    return names[0] if names else START_NODE
