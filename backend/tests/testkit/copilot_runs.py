"""Helpers for tests of the assistant's runs on a company copy: a copilot and a scripted graph.

`copilot_on` builds a process's copilot on a company copy (its supervisor not started) whose
runtime is the app's LangGraph runtime with the store's real saver, so its checkpoints,
interrupts, resumes and forks are the real ones. Its graph is the app's own on the fake model, or
`scripted_graph`: a short graph whose script says what a run does (read tools to call, write tools
to propose, how many sentences to answer with) and whose staging, approval gate, execution and
confirmation are the app's own steps. `as_user` opens a person's transaction; the rest read
what a run left behind, as the schema owner.
"""

import asyncio
import itertools
import random
import uuid
from collections import Counter
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from functools import partial
from typing import Any, Final

import httpx
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from testkit.databases import Database, fetch_all
from verve.ai.copilot import runs
from verve.ai.copilot.models import ActionStatus, RunEventType, RunStatus
from verve.ai.copilot.nodes.approval_gate import after_approval_gate, approval_gate
from verve.ai.copilot.nodes.common import run_tool, task_context
from verve.ai.copilot.nodes.confirm import confirm
from verve.ai.copilot.nodes.execute import execute
from verve.ai.copilot.nodes.load_context import load_context
from verve.ai.copilot.nodes.stage_proposals import after_stage_proposals, stage_proposals
from verve.ai.copilot.nodes.verify import after_verify, verify
from verve.ai.copilot.runtime.base import (
    END,
    Branch,
    CheckpointView,
    Edge,
    GraphSpec,
    NodeFunction,
    Outcome,
    RunHandle,
    StepRecord,
    TaskNodeFunction,
)
from verve.ai.copilot.runtime.langgraph import LangGraphRuntime
from verve.ai.copilot.runtime.store import CheckpointStore
from verve.ai.copilot.schemas import RunCreate
from verve.ai.copilot.state import (
    CopilotState,
    NodeName,
    ReleasedSentence,
    RunOutcome,
    StateUpdate,
    Task,
)
from verve.ai.llm import Gateway
from verve.ai.tools import call_tool
from verve.core.agent_faults import parse_agent_faults
from verve.core.broker import Broker
from verve.core.clock import Clock, FrozenClock, SystemTicker, Ticker
from verve.core.config import AppProfile, Settings
from verve.core.context import Channel, RequestContext, system_context
from verve.core.db import make_engine, make_session_factory, transaction
from verve.core.ids import IdFactory
from verve.core.payroll_rules import load_payroll_rules
from verve.core.rls import system_role
from verve.core.security import Principal
from verve.main import create_app

# The frozen clock's day in every test of the seeded company: Monday 26 October 2026.
TODAY: Final = date(2026, 10, 26)
# Real time for leases starts here in tests; `FrozenClock.advance` moves it.
LEASE_START: Final = datetime(2026, 10, 26, 4, 30, tzinfo=UTC)
# Priya's casual leave on Thursday and Friday, 2 of their 8 days.
CASUAL: Final = {
    "leave_type": "CL",
    "start_date": "2026-10-29",
    "end_date": "2026-10-30",
    "reason": "Family function",
}
WAIT_SECONDS: Final = 30.0
_COPILOTS: Final = itertools.count(11)


@dataclass
class Script:
    """What a scripted run does, step by step.

    Attributes:
        reads: Read tools the specialist step calls, as `(tool, args)`, with their events.
        writes: Write tools it then calls, as `(tool, args)`; each proposal is staged and the
            run waits for its asker's decisions.
        sentences: How many sentences the answer has.
        sentence_pause: Real seconds between two sentences.
        hold: When set, the answer waits for it before its first sentence (cancel tests).
        holds: Per question: the answer of a run asked that waits for its event.
        answering: Set when the answer step starts.
    """

    reads: Sequence[tuple[str, Mapping[str, Any]]] = ()
    writes: Sequence[tuple[str, Mapping[str, Any]]] = ()
    sentences: int = 1
    sentence_pause: float = 0.0
    hold: asyncio.Event | None = None
    holds: Mapping[str, asyncio.Event] = field(default_factory=dict)
    answering: asyncio.Event | None = None


def scripted_graph(script: Script) -> GraphSpec:
    """Return a short graph that does what `script` says, with the app's own action steps.

    ```
    load_context → specialist (the reads, then the writes proposed) → respond_direct (the answer)
    → verify → {end | stage_proposals → {end (a replay) | approval_gate → {execute | confirm}}}
    execute → confirm → end
    ```

    Loading the context, staging, the approval gate, execution and the confirmation are the
    graph's real steps.
    """
    return GraphSpec(
        entry=NodeName.LOAD_CONTEXT,
        nodes={
            NodeName.LOAD_CONTEXT: load_context,
            NodeName.SPECIALIST: partial(_specialist, script),
            NodeName.RESPOND_DIRECT: partial(_answer, script),
            NodeName.VERIFY: verify,
            NodeName.STAGE_PROPOSALS: stage_proposals,
            NodeName.APPROVAL_GATE: approval_gate,
            NodeName.EXECUTE: execute,
            NodeName.CONFIRM: confirm,
        },
        edges=(
            Edge(NodeName.LOAD_CONTEXT, NodeName.SPECIALIST),
            Edge(NodeName.SPECIALIST, NodeName.RESPOND_DIRECT),
            Edge(NodeName.RESPOND_DIRECT, NodeName.VERIFY),
            Edge(NodeName.EXECUTE, NodeName.CONFIRM),
            Edge(NodeName.CONFIRM, END),
        ),
        branches={
            NodeName.VERIFY: Branch(after_verify, (NodeName.STAGE_PROPOSALS, END)),
            NodeName.STAGE_PROPOSALS: Branch(after_stage_proposals, (NodeName.APPROVAL_GATE, END)),
            NodeName.APPROVAL_GATE: Branch(
                after_approval_gate, (NodeName.EXECUTE, NodeName.CONFIRM)
            ),
        },
    )


async def _specialist(
    script: Script, state: CopilotState, run: RunHandle, step: StepRecord
) -> StateUpdate:
    del step
    reading = task_context(run, "t1")
    for number, (tool, args) in enumerate(script.reads, start=1):
        await run_tool(run, reading, f"c{number}", tool, args)
    proposals = []
    for number, (tool, args) in enumerate(script.writes, start=1):
        result = await call_tool(task_context(run, f"t{number}"), tool, args)
        if result.proposal is None:
            raise AssertionError(f"{tool} proposed nothing: {result.text}")
        proposals.append(result.proposal.model_copy(update={"ordinal": number}))
    return {"proposals": [*state.proposals, *proposals]}


async def _answer(
    script: Script, state: CopilotState, run: RunHandle, step: StepRecord
) -> StateUpdate:
    del step
    if script.answering is not None:
        script.answering.set()
    if script.hold is not None:
        await script.hold.wait()
    if (held := script.holds.get(state.message)) is not None:
        await held.wait()
    sentences = list(state.answer)
    for index in range(script.sentences):
        # As the answer gate does: a cancelled run releases no more, and stops at the next step.
        if run.cancel_requested():
            break
        if index and script.sentence_pause:
            await asyncio.sleep(script.sentence_pause)
        sentence = ReleasedSentence(index=len(sentences), text=f"Sentence {index + 1}.")
        await run.emit(
            RunEventType.ANSWER_DELTA,
            {"index": sentence.index, "text": sentence.text, "citations": []},
        )
        sentences.append(sentence)
    return {"answer": sentences, "outcome": RunOutcome.ANSWERED}


@dataclass
class CountedRuntime:
    """A `GraphRuntime` for tests: the app's LangGraph runtime over a graph, its steps counted.

    Attributes:
        store: The checkpoint store (its saver keeps the checkpoints).
        spec: The graph: `scripted_graph(...)`, or the app's own.
        started: How often each run was started.
        resumed: How often each run was resumed.
        executed: How often each step ran, by run (a fan-out task by its node).
    """

    store: CheckpointStore
    spec: GraphSpec
    started: Counter[uuid.UUID] = field(default_factory=Counter)
    resumed: Counter[uuid.UUID] = field(default_factory=Counter)
    executed: Counter[tuple[uuid.UUID, str]] = field(default_factory=Counter)
    _runtime: LangGraphRuntime = field(init=False, repr=False)

    def __post_init__(self) -> None:
        counted = replace(
            self.spec,
            nodes={name: self._counted(name, step) for name, step in self.spec.nodes.items()},
            task_nodes={
                name: self._counted_task(name, step) for name, step in self.spec.task_nodes.items()
            },
        )
        self._runtime = LangGraphRuntime(counted, self.store, frozen=False)

    async def start(self, run: RunHandle, state: CopilotState) -> Outcome:
        """Run a new run from its first step."""
        self.started[run.run_id] += 1
        return await self._runtime.start(run, state)

    async def resume(self, run: RunHandle) -> Outcome:
        """Run a run on from its last checkpoint."""
        self.resumed[run.run_id] += 1
        return await self._runtime.resume(run)

    async def history(self, run_id: uuid.UUID) -> list[CheckpointView]:
        """Return the run's checkpoints, oldest first."""
        return await self._runtime.history(run_id)

    async def fork(self, run_id: uuid.UUID, checkpoint_id: str, new_run_id: uuid.UUID) -> None:
        """Copy a checkpoint to a new run."""
        await self._runtime.fork(run_id, checkpoint_id, new_run_id)

    def steps_of(self, run_id: uuid.UUID) -> dict[str, int]:
        """Return how often each step of one run ran."""
        return {name: count for (run, name), count in self.executed.items() if run == run_id}

    def _counted(self, name: NodeName, step: NodeFunction) -> NodeFunction:
        async def counted(state: CopilotState, run: RunHandle, record: StepRecord) -> StateUpdate:
            self.executed[(run.run_id, name.value)] += 1
            return await step(state, run, record)

        return counted

    def _counted_task(self, name: NodeName, step: TaskNodeFunction) -> TaskNodeFunction:
        async def counted(
            state: CopilotState, task: Task, run: RunHandle, record: StepRecord
        ) -> StateUpdate:
            self.executed[(run.run_id, name.value)] += 1
            return await step(state, task, run, record)

        return counted


@dataclass
class Harness:
    """A copilot on a company copy, with what a test steers.

    Attributes:
        company: The company copy.
        copilot: The process's copilot (its supervisor not started).
        runtime: Its graph's runtime, with its steps counted.
        sessions: The app role's sessions.
        lease_clock: Real time for its leases, which the test moves.
    """

    company: Database
    copilot: runs.Copilot
    runtime: CountedRuntime
    sessions: async_sessionmaker[AsyncSession]
    lease_clock: FrozenClock

    @property
    def deps(self) -> runs.CopilotDeps:
        """What its runs need."""
        return self.copilot.deps


@asynccontextmanager
async def copilot_on(
    company: Database,
    *,
    script: Script | None = None,
    graph: GraphSpec | None = None,
    max_active_runs: int = 2,
    faults: str = "",
    lease_clock: FrozenClock | None = None,
    broker: Broker | None = None,
    ticker: Ticker | None = None,
    owner: str = "api:test:1:0a1b2c3d",
    clock: Clock | None = None,
) -> AsyncIterator[Harness]:
    """Yield a copilot on the company copy, as an API process would build it.

    Its graph is `scripted_graph(script)`, or `graph` (the app's `GRAPH` on the fake model) when
    given; either runs on the app's LangGraph runtime. The supervisor is not started: a test starts
    it, or executes runs with `execute_turn`. On the way out the supervisor is stopped and every
    connection closed.
    """
    business = clock or FrozenClock(TODAY)
    leases = lease_clock or FrozenClock(TODAY)
    # Each copilot draws its own ids: two in one test (two processes) never make the same one.
    seed = 2 * next(_COPILOTS)
    engine = make_engine(company.app_url)
    sessions = make_session_factory(
        engine, clock=business, ids=IdFactory(business, random.Random(seed), "copilot")
    )
    settings = Settings(
        _env_file=None,
        app_profile=AppProfile.TEST,
        app_anchor_date=TODAY,
        database_url=SecretStr(company.app_url),
        agent_max_active_runs=max_active_runs,
        agent_faults=parse_agent_faults(faults),
    )
    gateway = Gateway.fake(ticker=ticker or SystemTicker())
    copilot = runs.build_copilot(
        settings,
        sessions=sessions,
        gateway=gateway,
        clock=business,
        ids=IdFactory(business, random.Random(seed + 1), "runs"),
        rules=load_payroll_rules(None),
        broker=broker,
        lease_clock=leases,
        owner_id=owner,
    )
    runtime = CountedRuntime(copilot.deps.store, graph or scripted_graph(script or Script()))
    copilot.deps.runtime = runtime
    try:
        yield Harness(company, copilot, runtime, sessions, leases)
    finally:
        await copilot.supervisor.stop()
        await copilot.aclose()
        await gateway.aclose()
        await engine.dispose()


@asynccontextmanager
async def api_of(
    company: Database, test: Harness
) -> AsyncIterator[tuple[FastAPI, httpx.AsyncClient]]:
    """Yield the API on the company copy with the test's copilot in it, and a client for it.

    The copilot stays the test's: the API's lifespan neither builds, starts nor stops one.
    """
    settings = Settings(
        _env_file=None,
        app_profile=AppProfile.TEST,
        app_anchor_date=TODAY,
        database_url=SecretStr(company.app_url),
    )
    app = create_app(settings, lease_clock=test.lease_clock, copilot=test.copilot)
    transport = httpx.ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://testserver") as client,
    ):
        yield app, client


@asynccontextmanager
async def as_user(
    sessions: async_sessionmaker[AsyncSession], principal: Principal
) -> AsyncIterator[AsyncSession]:
    """Open a transaction as a signed-in person on the web app."""
    async with transaction(sessions, user_context(principal)) as session:
        yield session


def user_context(principal: Principal) -> RequestContext:
    """Return a signed-in person's context on the web app."""
    return RequestContext(principal=principal, channel=Channel.UI)


async def ask(
    sessions: async_sessionmaker[AsyncSession], principal: Principal, message: str = "Hello"
) -> uuid.UUID:
    """Start a conversation as `principal` and return its first run, queued and committed."""
    async with as_user(sessions, principal) as session:
        started = await runs.start_thread(session, principal, RunCreate(message=message))
    return started.run.id


async def as_system(
    sessions: async_sessionmaker[AsyncSession], read: Callable[[AsyncSession], Any]
) -> Any:
    """Run `read` in a system transaction past row-level security and return what it returns."""
    async with transaction(sessions, system_context("tests")) as session, system_role(session):
        return await read(session)


def events_of(company: Database, run_id: uuid.UUID) -> list[tuple[int, str, dict[str, Any]]]:
    """Return a run's stored events, in order: their number, type and data."""
    return [
        (int(seq), str(kind), dict(data))
        for seq, kind, data in fetch_all(
            company.owner_url,
            "SELECT seq, type, data FROM ai.agent_events WHERE run_id = %s ORDER BY seq",
            (run_id,),
        )
    ]


def types_of(company: Database, run_id: uuid.UUID) -> list[str]:
    """Return the types of a run's stored events, in order."""
    return [kind for _, kind, _ in events_of(company, run_id)]


def status_of(company: Database, run_id: uuid.UUID) -> RunStatus:
    """Return where a run stands."""
    ((status,),) = fetch_all(
        company.owner_url, "SELECT status FROM ai.agent_runs WHERE id = %s", (run_id,)
    )
    return RunStatus(status)


def actions_of(company: Database, run_id: uuid.UUID) -> list[tuple[uuid.UUID, ActionStatus]]:
    """Return a run's actions with their status, in their order."""
    return [
        (uuid.UUID(str(action_id)), ActionStatus(status))
        for action_id, status in fetch_all(
            company.owner_url,
            "SELECT id, status FROM ai.agent_actions WHERE run_id = %s ORDER BY ordinal",
            (run_id,),
        )
    ]


def preview_digest(company: Database, action_id: uuid.UUID) -> str:
    """Return an action's preview digest, as its card shows it."""
    ((digest,),) = fetch_all(
        company.owner_url,
        "SELECT preview_sha256 FROM ai.agent_actions WHERE id = %s",
        (action_id,),
    )
    return str(digest)


async def until_status(
    company: Database, run_id: uuid.UUID, *statuses: RunStatus, seconds: float = WAIT_SECONDS
) -> RunStatus:
    """Wait until a run reaches one of `statuses` (real time), failing the test after `seconds`."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + seconds
    while (status := status_of(company, run_id)) not in statuses:
        assert loop.time() < deadline, f"run {run_id} is still {status}"
        await asyncio.sleep(0.05)
    return status


async def until(check: Callable[[], bool], what: str, *, seconds: float = WAIT_SECONDS) -> None:
    """Wait until `check()` holds (real time), failing the test after `seconds`."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + seconds
    while not check():
        assert loop.time() < deadline, f"still waiting for {what}"
        await asyncio.sleep(0.05)


def expire_leases(test: Harness) -> None:
    """Move real time past every lease the copilot gave."""
    test.lease_clock.advance(runs.LEASE + timedelta(seconds=1))
