"""Helpers for tests of the assistant: run states, tool specs and results, model requests, and
a harness that runs the graph with its events in a list.
"""

import random
import uuid
from collections.abc import AsyncIterator, Coroutine, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Final, cast

import pytest
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verve.ai.copilot import actions
from verve.ai.copilot.budgets import ActiveTime, start_budget
from verve.ai.copilot.graph import build_runtime
from verve.ai.copilot.models import RunEventType
from verve.ai.copilot.nodes import approval_gate
from verve.ai.copilot.runtime.base import (
    Cancelled,
    Finished,
    GraphRuntime,
    Outcome,
    RunHandle,
    StepRecord,
)
from verve.ai.copilot.runtime.store import CheckpointStore, NullCheckpointStore
from verve.ai.copilot.state import Asker, CopilotState, Decision, NodeName, Turn
from verve.ai.llm.budgets import RunBudget
from verve.ai.llm.gateway import Gateway
from verve.ai.llm.types import BudgetClass, LLMRequest, Message, PromptRef, Purpose, Tier, ToolSpec
from verve.ai.text.dates import calendar_block
from verve.ai.tools import execute as executing
from verve.ai.tools.base import (
    ActionResult,
    ProposedAction,
    Provenance,
    Specialist,
    ToolCandidate,
    ToolContext,
    ToolErrorKind,
    ToolFailure,
    ToolResult,
    args_sha256,
    canonical_sha256,
)
from verve.core.agent_faults import NO_AGENT_FAULTS, AgentFaults, SimulatedCrash
from verve.core.clock import Clock, FrozenClock, Ticker
from verve.core.config import DEFAULT_GUARD_FLAG_THRESHOLD
from verve.core.context import agent_context
from verve.core.ids import IdFactory
from verve.core.payroll_rules import load_payroll_rules
from verve.core.security import Principal, Role

# The evals' anchor: Monday 26 October 2026.
TODAY: Final = date(2026, 10, 26)
ASKER_NAME: Final = "Asha Rao"
# The leave request of the journeys, with the en dash people type.
J7_MESSAGE: Final = "apply casual leave next Thu\u2013Fri"


def copilot_state(
    message: str,
    *,
    role: Role = Role.EMPLOYEE,
    last_turn: Turn | None = None,
    today: date = TODAY,
    holidays: dict[date, str] | None = None,
) -> CopilotState:
    """Return a new run's state for a message, with the calendar from `today`."""
    return CopilotState(
        run_id=uuid.uuid4(),
        thread_id=uuid.uuid4(),
        user=Asker(
            user_id=uuid.uuid4(), employee_id=uuid.uuid4(), role=role, display_name=ASKER_NAME
        ),
        today=today,
        message=message,
        last_turn=last_turn,
        calendar=calendar_block(today, holidays or {}),
    )


def tool_spec(name: str, *args: str) -> ToolSpec:
    """Return a tool's spec whose schema names `args` (all strings)."""
    return ToolSpec(
        name=name,
        description=f"The {name} tool.",
        parameters={
            "type": "object",
            "properties": {arg: {"type": "string"} for arg in args},
            "additionalProperties": False,
        },
    )


def tool_result(
    tool: str, text: str, *, args: dict[str, Any] | None = None, data: dict[str, Any] | None = None
) -> ToolResult:
    """Return a tool's result with data, as `call_tool` builds it."""
    called = args or {}
    given = data or {"text": text}
    return ToolResult(
        tool=tool,
        args=called,
        ok=True,
        data=given,
        text=text,
        provenance=Provenance(
            tool=tool, args_sha256=args_sha256(called), result_sha256=canonical_sha256(given)
        ),
    )


def tool_failure(
    tool: str,
    kind: ToolErrorKind,
    message: str,
    *,
    candidates: Sequence[ToolCandidate] = (),
    args: dict[str, Any] | None = None,
) -> ToolResult:
    """Return a failed tool call's result, as `call_tool` builds it."""
    called = args or {}
    return ToolResult(
        tool=tool,
        args=called,
        ok=False,
        text=message,
        provenance=Provenance(
            tool=tool, args_sha256=args_sha256(called), result_sha256=canonical_sha256({})
        ),
        error=ToolFailure(kind=kind, message=message, candidates=list(candidates)),
    )


def model_request(
    purpose: Purpose,
    prompt: PromptRef,
    *,
    tier: Tier = Tier.FAST,
    tools: Sequence[ToolSpec] = (),
    messages: Sequence[Message] = (),
) -> LLMRequest:
    """Return an interactive request for one of the assistant's prompts."""
    return LLMRequest(
        purpose=purpose,
        tier=tier,
        prompt=prompt,
        tools=list(tools),
        messages=list(messages),
        budget_class=BudgetClass.INTERACTIVE,
    )


def asker_state(
    principal: Principal,
    message: str,
    *,
    run_id: uuid.UUID,
    display_name: str = ASKER_NAME,
    today: date = TODAY,
) -> CopilotState:
    """Return the state a run for `principal` starts from, as the executor builds it."""
    return CopilotState(
        run_id=run_id,
        thread_id=uuid.uuid4(),
        user=Asker(
            user_id=principal.user_id,
            employee_id=principal.employee_id,
            role=principal.role,
            display_name=display_name,
        ),
        today=today,
        message=message,
    )


def tool_context(
    sessions: async_sessionmaker[AsyncSession] | None,
    principal: Principal,
    *,
    gateway: Gateway,
    run_id: uuid.UUID,
    today: date = TODAY,
    clock: Clock | None = None,
    faults: AgentFaults = NO_AGENT_FAULTS,
) -> ToolContext:
    """Return the tools' context of a run; without sessions, for steps that read no data."""
    business = clock if clock is not None else FrozenClock(today)
    return ToolContext(
        # The steps of a run without a database read nothing (`load_context` checks).
        sessions=cast("async_sessionmaker[AsyncSession]", sessions),
        context=agent_context(principal, run_id),
        clock=business,
        ids=IdFactory(business, random.Random(0), "test"),
        gateway=gateway,
        rules=load_payroll_rules(None),
        today=today,
        run_id=run_id,
        faults=faults,
    )


@dataclass(frozen=True, slots=True)
class RecordedEvent:
    """One event a run appended, as the harness keeps it."""

    seq: int
    type: str
    data: dict[str, Any]
    sensitive: bool


class Harness:
    """A run's handle (`RunHandle`) for tests: its dependencies, and its events in a list.

    `node(...)` acts as the executor's does: `node.started`, an injected crash or delay, then
    `node.completed` with the step's calls, outcome and cached flag. `cancel_after` asks the run to
    stop once that node completes.

    Args:
        tools: The tools' context (its gateway and run id are the run's).
        ticker: Real time, for active time and node milliseconds.
        faults: Faults injected into the run.
        budget: The run's chat budget; the widest route's when omitted.
        active_seconds: The run's active time limit.
        guard_flag_threshold: The guard model's score that flags a message.
    """

    def __init__(
        self,
        tools: ToolContext,
        ticker: Ticker,
        *,
        faults: AgentFaults = NO_AGENT_FAULTS,
        budget: RunBudget | None = None,
        active_seconds: float = 90.0,
        guard_flag_threshold: float = DEFAULT_GUARD_FLAG_THRESHOLD,
    ) -> None:
        self._tools = tools
        self._ticker = ticker
        self.injected = faults
        self._budget = budget if budget is not None else start_budget()
        self._active = ActiveTime(ticker, limit_seconds=active_seconds)
        self._guard_flag_threshold = guard_flag_threshold
        self.events: list[RecordedEvent] = []
        self.cancelled = False
        self.cancel_after: NodeName | None = None

    @property
    def run_id(self) -> uuid.UUID:
        """The run."""
        return self._tools.run_id

    @property
    def gateway(self) -> Gateway:
        """The model gateway."""
        return self._tools.gateway

    @property
    def tools(self) -> ToolContext:
        """The tools' context."""
        return self._tools

    @property
    def budget(self) -> RunBudget:
        """The run's chat budget."""
        return self._budget

    @property
    def active(self) -> ActiveTime:
        """The run's active time."""
        return self._active

    @property
    def guard_flag_threshold(self) -> float:
        """The guard model's score that flags a message."""
        return self._guard_flag_threshold

    @property
    def faults(self) -> AgentFaults:
        """Faults injected into the run; a test may change `injected` between two segments."""
        return self.injected

    def cancel_requested(self) -> bool:
        """Whether the run was asked to stop."""
        return self.cancelled

    @asynccontextmanager
    async def node(
        self, name: NodeName, *, task_id: str | None = None, specialist: Specialist | None = None
    ) -> AsyncIterator[StepRecord]:
        """Wrap one step with its events, acting out the faults injected for it."""
        await self.emit(
            RunEventType.NODE_STARTED, {"node": name, "task_id": task_id, "specialist": specialist}
        )
        if self.injected.crashes_in(name):
            raise SimulatedCrash(f"An injected crash in {name}.")
        if (delay := self.injected.delay_in(name)) > 0:
            await self._ticker.sleep(delay)
        started = self._ticker.monotonic()
        record = StepRecord()
        yield record
        await self.emit(
            RunEventType.NODE_COMPLETED,
            {
                "node": name,
                "task_id": task_id,
                "ms": round((self._ticker.monotonic() - started) * 1000),
                "calls": [call.purpose.value for call in record.calls],
                "outcome": record.outcome,
                "cached": record.cached,
            },
        )
        if name == self.cancel_after:
            self.cancelled = True

    async def emit(
        self,
        type: str,  # noqa: A002 - the event's type, as it is named on the wire
        data: Mapping[str, Any],
        *,
        sensitive: bool = False,
    ) -> int:
        """Keep an event and return its sequence number."""
        self.events.append(RecordedEvent(len(self.events) + 1, type, dict(data), sensitive))
        return len(self.events)

    def of_type(self, type_: str) -> list[dict[str, Any]]:
        """Return the data of every event of one type, in order."""
        return [event.data for event in self.events if event.type == type_]

    def completed(self) -> list[str]:
        """Return the nodes that completed, in order (a task's as `node:task`)."""
        return [
            str(data["node"]) if data["task_id"] is None else f"{data['node']}:{data['task_id']}"
            for data in self.of_type(RunEventType.NODE_COMPLETED)
        ]

    def answer(self) -> str:
        """Return the released answer, its sentences joined."""
        return " ".join(str(data["text"]) for data in self.of_type(RunEventType.ANSWER_DELTA))


def _harness_check(handle: Harness) -> RunHandle:
    # The harness is a run's handle: checked here, once, by the type checker.
    return handle


class MemoryCheckpointStore(NullCheckpointStore):
    """Checkpoints in this process's memory, through LangGraph's in-memory saver."""

    def __init__(self) -> None:
        self._saver = InMemorySaver()

    @property
    def saver(self) -> BaseCheckpointSaver[str] | None:
        """The in-memory saver."""
        return self._saver


@dataclass
class FakeActions:
    """Stands in for stored actions: staging, the asker's decisions and execution, in memory.

    `install` puts it in place of `actions.stage_actions`, `approval_gate.read_decisions` and
    `execute.execute_action`. Executing an action twice returns its first result, as the stored
    one does.

    Attributes:
        staged: The staged proposals, by id.
        decisions: The decisions made so far, by action id.
        results: What each execution returned, by action id.
        executions: How often each action reached execution (a repeat finds its result).
        refuse: Actions whose execution is refused.
    """

    staged: dict[uuid.UUID, ProposedAction] = field(default_factory=dict)
    decisions: dict[uuid.UUID, Decision] = field(default_factory=dict)
    results: dict[uuid.UUID, ActionResult] = field(default_factory=dict)
    executions: list[uuid.UUID] = field(default_factory=list)
    refuse: set[uuid.UUID] = field(default_factory=set)

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Put the fake in place of the stored actions."""
        monkeypatch.setattr(actions, "stage_actions", self.stage)
        monkeypatch.setattr(approval_gate, "read_decisions", self.read)
        monkeypatch.setattr(executing, "execute_action", self.execute)

    async def stage(
        self, session: AsyncSession, run: RunHandle, proposals: Sequence[ProposedAction]
    ) -> list[uuid.UUID]:
        """Keep the proposals (once each)."""
        del session, run
        for proposal in proposals:
            self.staged.setdefault(proposal.id, proposal)
        return [proposal.id for proposal in proposals]

    async def read(
        self, sessions: async_sessionmaker[AsyncSession], action_ids: Sequence[uuid.UUID]
    ) -> Mapping[uuid.UUID, Decision | None]:
        """Return the decisions made so far; `None` for an action still waiting."""
        del sessions
        return {action_id: self.decisions.get(action_id) for action_id in action_ids}

    async def execute(self, ctx: ToolContext, action_id: uuid.UUID) -> ActionResult:
        """Carry out an action once; a repeat returns the first result."""
        del ctx
        self.executions.append(action_id)
        if action_id in self.refuse:
            raise executing.ActionRefused("The action was not approved by its asker.")
        if action_id not in self.results:
            proposal = self.staged[action_id]
            self.results[action_id] = ActionResult(
                action_id=action_id,
                tool=proposal.tool,
                ok=True,
                code="LV-0101",
                status="pending",
                link="/app/leave",
                approver="Arjun Mehta",
            )
        return self.results[action_id]


@dataclass
class GraphTurn:
    """One run of the graph in a test: its runtime, its handle, and where it stopped last.

    Attributes:
        runtime: The runtime it runs on (its checkpoints).
        run: Its handle, which holds its events.
        first: The state it starts from.
        outcome: Where it stopped last; `None` before it starts or after a crash.
    """

    runtime: GraphRuntime
    run: Harness
    first: CopilotState
    outcome: Outcome | None = None

    @property
    def state(self) -> CopilotState:
        """The state it ended or was cancelled with."""
        if not isinstance(self.outcome, Finished | Cancelled):
            raise TypeError(f"The run did not end: {self.outcome}")
        return self.outcome.state

    async def start(self) -> Outcome:
        """Run it from its first step to its first stop, counting its active time."""
        return await self._segment(self.runtime.start(self.run, self.first))

    async def resume(self) -> Outcome:
        """Resume it from its last checkpoint, counting its active time again."""
        return await self._segment(self.runtime.resume(self.run))

    async def _segment(self, running: Coroutine[Any, Any, Outcome]) -> Outcome:
        self.outcome = None
        self.run.active.start()
        try:
            self.outcome = await running
        finally:
            self.run.active.stop()
        return self.outcome


def graph_turn(
    sessions: async_sessionmaker[AsyncSession] | None,
    principal: Principal,
    message: str,
    *,
    gateway: Gateway,
    frozen: bool = True,
    store: CheckpointStore | None = None,
    faults: AgentFaults = NO_AGENT_FAULTS,
) -> GraphTurn:
    """Return a new turn on the graph, ready to start, as the executor would build it."""
    run_id = uuid.uuid4()
    ctx = tool_context(sessions, principal, gateway=gateway, run_id=run_id, faults=faults)
    harness = Harness(ctx, gateway.ticker, faults=faults)
    runtime = build_runtime(store if store is not None else MemoryCheckpointStore(), frozen=frozen)
    return GraphTurn(runtime, harness, asker_state(principal, message, run_id=run_id))


async def start_turn(
    sessions: async_sessionmaker[AsyncSession] | None,
    principal: Principal,
    message: str,
    *,
    gateway: Gateway,
    frozen: bool = True,
    store: CheckpointStore | None = None,
    faults: AgentFaults = NO_AGENT_FAULTS,
) -> GraphTurn:
    """Run a new turn on the graph to its first stop."""
    turn = graph_turn(
        sessions, principal, message, gateway=gateway, frozen=frozen, store=store, faults=faults
    )
    await turn.start()
    return turn
