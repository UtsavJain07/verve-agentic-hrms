"""The seam between the graph and the runtime that runs it.

The graph (`GraphSpec`) is plain data and functions: nodes are `async def node(state, run, step)
-> StateUpdate` over `CopilotState`, filling their step's `StepRecord`; a branch (`Branch`) picks
the next node after a node, or fans out with one `Send` per task; a node that needs the asker's
decision raises `Interrupt` with the proposed actions' ids. A `GraphRuntime` runs the graph for
a run (`RunHandle`): it checkpoints after every node and every fan-out task, reads the cancel flag
between nodes, wraps every step in `RunHandle.node` (which emits `node.started` and
`node.completed`, the latter with the step's model calls from its `StepRecord`), and ends with an
`Outcome`: `Finished`, `Interrupted` or `Cancelled`.
"""

import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from typing import Any, Final, Protocol, Self

from pydantic import BaseModel, ConfigDict

from verve.ai.copilot.budgets import ActiveTime
from verve.ai.copilot.state import CopilotState, NodeName, StateUpdate, Task
from verve.ai.llm.budgets import RunBudget
from verve.ai.llm.gateway import Gateway
from verve.ai.llm.types import LLMRequest, LLMResponse, Purpose
from verve.ai.tools.base import Specialist, ToolContext
from verve.core.agent_faults import AgentFaults
from verve.core.schemas import Instant

# Where an edge goes to finish the run.
END: Final = "end"


@dataclass(frozen=True, slots=True)
class Send:
    """A fan-out: run `node` once for `task`, beside the other tasks of the same step.

    Attributes:
        node: The node that works on the task.
        task: The task.
    """

    node: NodeName
    task: Task


class Interrupt(Exception):
    """Raised by a node to pause the run until the asker decides on proposed actions.

    The node runs again from its start when the run resumes, so it must have no side effect
    before it raises.

    Args:
        proposal_ids: The proposed actions waiting for a decision.
    """

    def __init__(self, proposal_ids: Sequence[uuid.UUID]) -> None:
        self.proposal_ids = tuple(proposal_ids)
        super().__init__(f"Waiting for decisions on {len(self.proposal_ids)} actions.")


@dataclass(frozen=True, slots=True)
class Finished:
    """The run reached the end of the graph.

    Attributes:
        state: Its final state.
    """

    state: CopilotState


@dataclass(frozen=True, slots=True)
class Interrupted:
    """The run paused for the asker's decisions.

    Attributes:
        proposal_ids: The actions waiting for a decision.
    """

    proposal_ids: tuple[uuid.UUID, ...]


@dataclass(frozen=True, slots=True)
class Cancelled:
    """The run stopped between two steps because the asker cancelled it.

    Attributes:
        state: Its state when it stopped.
    """

    state: CopilotState


type Outcome = Finished | Interrupted | Cancelled
"""Where a run stopped."""


class CheckpointView(BaseModel):
    """A checkpoint as the Inspector lists it.

    Attributes:
        id: The checkpoint's id, which a replay starts from.
        step: Its number within the run.
        node: The step it was written after.
        next: The steps that come next.
        at: When it was written.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    step: int
    node: str
    next: list[str]
    at: Instant


@dataclass(frozen=True, slots=True)
class ModelCall:
    """One model call a step made, as `node.completed` reports it (the fields of `CallInfo`).

    Attributes:
        purpose: Why it was made.
        model: The model that answered.
        prompt_id: The prompt.
        prompt_version: The prompt's version.
        tokens_in: Tokens sent.
        tokens_out: Tokens received.
        ms: How long it took.
        cassette: How the recordings were used: `none`, `hit` or `recorded`.
    """

    purpose: Purpose
    model: str
    prompt_id: str | None
    prompt_version: int | None
    tokens_in: int
    tokens_out: int
    ms: int
    cassette: str | None = None

    @classmethod
    def of(cls, request: LLMRequest, response: LLMResponse) -> Self:
        """Return the call a request and its response make."""
        return cls(
            purpose=request.purpose,
            model=response.model,
            prompt_id=request.prompt.id,
            prompt_version=request.prompt.version,
            tokens_in=response.usage.input_tokens,
            tokens_out=response.usage.output_tokens,
            ms=response.latency_ms,
            cassette=response.cassette,
        )


@dataclass(slots=True)
class StepRecord:
    """What one step did, filled in by the step and reported by `node.completed`.

    Attributes:
        calls: Its model calls, in order.
        outcome: What it decided, in a word, when it decides something (such as the route).
        cached: Whether the router's answer came from the cache, with no call.
    """

    calls: list[ModelCall] = field(default_factory=list)
    outcome: str | None = None
    cached: bool = False

    def add_call(self, request: LLMRequest, response: LLMResponse) -> None:
        """Record a model call the step made."""
        self.calls.append(ModelCall.of(request, response))

    @property
    def tokens_in(self) -> int:
        """Tokens the step's calls sent."""
        return sum(call.tokens_in for call in self.calls)

    @property
    def tokens_out(self) -> int:
        """Tokens the step's calls received."""
        return sum(call.tokens_out for call in self.calls)

    def usage(self) -> dict[str, int]:
        """Return what the step spent, as a usage update (`state.merge_usage` adds it)."""
        return {
            "calls": len(self.calls),
            "tokens_in": self.tokens_in,
            "tokens_out": self.tokens_out,
        }


class RunHandle(Protocol):
    """What the runtime and the nodes of one run are given.

    It holds the run's dependencies (the gateway, the tools' context, the budget, the active
    time, the injected faults) and its events: `node(...)` wraps each step, emitting
    `node.started`, then `node.completed` with the step's `StepRecord`: its calls, tokens and
    milliseconds.
    """

    @property
    def run_id(self) -> uuid.UUID:
        """The run."""

    @property
    def gateway(self) -> Gateway:
        """The model gateway; every model call goes through it."""

    @property
    def guard_flag_threshold(self) -> float:
        """The guard model's score, 0 to 1, that flags the asker's message once its tier is on."""

    @property
    def tools(self) -> ToolContext:
        """The context every tool call of the run is given."""

    @property
    def budget(self) -> RunBudget:
        """The run's chat budget, narrowed to its route once routed."""

    @property
    def active(self) -> ActiveTime:
        """The run's active time."""

    @property
    def faults(self) -> AgentFaults:
        """Faults injected into the run (dev and test only)."""

    def cancel_requested(self) -> bool:
        """Whether the asker asked to cancel; read between steps and between sentences."""

    def node(
        self, name: NodeName, *, task_id: str | None = None, specialist: Specialist | None = None
    ) -> AbstractAsyncContextManager[StepRecord]:
        """Wrap one step with its events, acting out the faults injected for it.

        On entry: `node.started`, then a crash or a delay injected for the step; the step gets
        a new `StepRecord` to fill. On a normal exit: `node.completed`, with the step's
        milliseconds and the record's `calls` (as `CallInfo`s), `outcome` and `cached`.
        """

    async def emit(
        self,
        type: str,  # noqa: A002 - the event's type, as it is named on the wire
        data: Mapping[str, Any],
        *,
        sensitive: bool = False,
    ) -> int:
        """Append an event to the run's log and return its sequence number."""


type NodeFunction = Callable[[CopilotState, RunHandle, StepRecord], Awaitable[StateUpdate]]
"""A node: reads the state, fills its step's record, returns the fields it changes."""

type TaskNodeFunction = Callable[
    [CopilotState, Task, RunHandle, StepRecord], Awaitable[StateUpdate]
]
"""A fan-out node: works on one task of the plan; returns only `findings` and `usage`."""

type Decide = Callable[[CopilotState], str | Sequence[Send]]
"""Picks the next node after a node, or fans out with one `Send` per task."""


@dataclass(frozen=True, slots=True)
class Branch:
    """A conditional edge: where a node may lead, and how the next one is picked.

    Attributes:
        decide: Picks the next node, or the fan-out's `Send`s.
        targets: Every node `decide` may pick (or `END`); a pick outside them is an error.
    """

    decide: Decide
    targets: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Edge:
    """An unconditional edge.

    Attributes:
        source: The node it leaves.
        target: The node it reaches, or `END`.
    """

    source: NodeName
    target: str


@dataclass(frozen=True, slots=True)
class GraphSpec:
    """The graph a runtime runs: its nodes, its edges and its branches.

    Attributes:
        entry: The first node.
        nodes: The nodes, by name.
        edges: The unconditional edges.
        task_nodes: The fan-out nodes, by name.
        branches: The conditional edges, by the node they leave.
    """

    entry: NodeName
    nodes: Mapping[NodeName, NodeFunction]
    edges: Sequence[Edge]
    task_nodes: Mapping[NodeName, TaskNodeFunction] = field(default_factory=dict)
    branches: Mapping[NodeName, Branch] = field(default_factory=dict)

    def edges_into(self, target: str) -> set[str]:
        """Return every node with an edge, plain or conditional, into `target`."""
        plain = {edge.source.value for edge in self.edges if edge.target == target}
        branched = {
            source.value for source, branch in self.branches.items() if target in branch.targets
        }
        return plain | branched


class GraphRuntime(Protocol):
    """Runs the graph for one run at a time, checkpointing as it goes."""

    async def start(self, run: RunHandle, state: CopilotState) -> Outcome:
        """Run a new run from its first step to its next stop."""

    async def resume(self, run: RunHandle) -> Outcome:
        """Run an interrupted or paused run on from its last checkpoint."""

    async def history(self, run_id: uuid.UUID) -> list[CheckpointView]:
        """Return the run's checkpoints, oldest first."""

    async def fork(self, run_id: uuid.UUID, checkpoint_id: str, new_run_id: uuid.UUID) -> None:
        """Copy a run's checkpoint to a new run, which a replay then runs on from."""
