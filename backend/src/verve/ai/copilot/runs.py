"""Runs: how a turn is queued, claimed, executed, recovered and cancelled.

A turn starts as a run `queued` (`start_thread`, `start_run`). Each API process has one `Copilot`:
its dependencies (`CopilotDeps`) and a `RunSupervisor`, which claims queued runs (oldest first,
`FOR UPDATE SKIP LOCKED`, up to `AGENT_MAX_ACTIVE_RUNS` at a time) and executes each to its next
stop: the end, a pause for the asker's decisions, or a cancel. While a process executes a run it
holds the run's lease, which its heartbeat moves 30 seconds ahead every 10; a run whose lease
expired (its process died) is found by `recover_expired`, at startup and every 15 seconds, and
marked `interrupted` so its asker can resume it from its last checkpoint. Leases read real time
(`lease_clock`), never the frozen business clock; a run's active time reads the ticker.

`execute_turn` executes one queued run without a supervisor (the eval runner, tests). The
executor writes run state, events and the answer as the system; every tool call and every
executed action runs as the asker (`agent_context`), so row-level security applies to them.
"""

import asyncio
import math
import secrets
import statistics
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from typing import Annotated, Any, Final, cast

import structlog
from fastapi import Depends, Request
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verve.ai.copilot.actions import (
    RunNotWaiting,
    cancel_run_rows,
    cards_for,
    close_proposed,
    expire_if_overdue,
    hides_pay,
    run_body,
    send_new_previews,
)
from verve.ai.copilot.budgets import START_BUDGET, ActiveTime
from verve.ai.copilot.events import EventLog, recorded_results, stored_data
from verve.ai.copilot.graph import build_runtime
from verve.ai.copilot.models import (
    ENDED_STATUSES,
    OWNER_ID_MAX,
    ActionStatus,
    AgentActionRow,
    AgentEventRow,
    AgentFeedbackRow,
    AgentMessageRow,
    AgentRunRow,
    AgentThreadRow,
    ChatRole,
    RunEventType,
    RunStatus,
    append_event_row,
    queue_position,
)
from verve.ai.copilot.runtime.base import (
    Cancelled,
    Finished,
    GraphRuntime,
    Interrupted,
    Outcome,
    StepRecord,
)
from verve.ai.copilot.runtime.store import (
    CheckpointStore,
    NullCheckpointStore,
    PostgresCheckpointStore,
)
from verve.ai.copilot.schemas import (
    CopilotRunSummary,
    InterruptReason,
    Run,
    RunCreate,
    RunFeedback,
    RunFeedbackIn,
    ThreadStarted,
)
from verve.ai.copilot.state import (
    Asker,
    CopilotState,
    NodeName,
    PageContext,
    RunOutcome,
    RunUsage,
    Turn,
)
from verve.ai.copilot.threads import (
    new_thread,
    own_thread,
    record_turn,
    run_summaries,
    thread_summary,
    turn_context,
)
from verve.ai.llm.budgets import RunBudget
from verve.ai.llm.gateway import Gateway
from verve.ai.tools.base import SandboxResults, Specialist, ToolContext, ToolError
from verve.ai.tools.previews import recompute
from verve.ai.tracing import root_span
from verve.core.agent_faults import NO_AGENT_FAULTS, AgentFaults, SimulatedCrash
from verve.core.broker import Broker
from verve.core.clock import COMPANY_TZ, Clock, Ticker
from verve.core.config import (
    DEFAULT_AGENT_ACTIVE_SECONDS,
    DEFAULT_AGENT_MAX_ACTIVE_RUNS,
    DEFAULT_GUARD_FLAG_THRESHOLD,
    Settings,
)
from verve.core.context import agent_context, system_context
from verve.core.db import session_clock, session_ids, transaction, violated_constraint
from verve.core.errors import Conflict, Forbidden, NotFound, ServiceUnavailable
from verve.core.ids import IdFactory
from verve.core.pagination import decode_cursor, key_text, key_uuid, page_of
from verve.core.rls import system_role
from verve.core.security import Principal, Role
from verve.metrics import metrics
from verve.modules.approvals.errors import ApprovalDecided, PreviewChanged
from verve.modules.audit import service as audit
from verve.modules.identity.models import User
from verve.modules.org.cards import full_name
from verve.modules.org.models import Employee
from verve.modules.payroll.rules import RulesBook

log = structlog.get_logger(__name__)

__all__ = ["RunNotWaiting"]

OWNER_HOST_MAX: Final = 64
UNAVAILABLE_MESSAGE: Final = "The assistant is not available: the database is not configured."
SYSTEM_REASON: Final = "copilot_runs"
# The supervisor's rhythm, in seconds of the ticker; the lease, in real time.
CLAIM_SECONDS: Final = 1.0
HEARTBEAT_SECONDS: Final = 10.0
RECOVERY_SECONDS: Final = 15.0
ANNOUNCE_SECONDS: Final = 5.0
LEASE: Final = timedelta(seconds=30)
HEARTBEAT: Final = timedelta(seconds=HEARTBEAT_SECONDS)
# The expected wait: the median active time of the last 20 completed runs, or 10 seconds until
# there are 5 of them.
WAIT_SAMPLE: Final = 20
WAIT_MIN_SAMPLE: Final = 5
DEFAULT_RUN_SECONDS: Final = 10.0
INTERNAL: Final = "internal"
FAILED_MESSAGE: Final = "Something went wrong while answering. Try again in a moment."
RUNS_LISTING: Final = "copilot:runs"
OPEN_RUN_INDEX: Final = "uq_agent_runs_thread_open"
ADMINS_ONLY: Final = "Only admins may list runs by person."


class RunActive(Conflict):
    """The conversation already has an open run, or the run has not finished (409)."""

    slug = "run-active"
    title = "A run is still open"


class RunFinished(Conflict):
    """The run has finished, so it cannot be cancelled (409)."""

    slug = "run-finished"
    title = "The run has finished"


class RunNotInterrupted(Conflict):
    """The run was not interrupted, so there is nothing to resume (409)."""

    slug = "run-not-interrupted"
    title = "The run was not interrupted"


@dataclass(slots=True)
class CopilotDeps:
    """What runs need, built once per process.

    Attributes:
        sessions: The app role's sessions.
        gateway: The model gateway.
        clock: Business time.
        ids: New ids.
        ticker: Real time for active time and the supervisor's loops.
        lease_clock: Real time for leases and heartbeats.
        rules: The payroll rules.
        events: The event log.
        runtime: Runs the graph.
        store: Keeps the checkpoints.
        broker: Tells streams that a run has new events.
        faults: Faults injected into runs (dev and test only).
        max_active_runs: Runs executed at once by this process.
        active_seconds: A run's active time limit.
        analytics_sessions: The sessions the analytics views are queried on; `None` without them.
        guard_flag_threshold: The guard model's score that flags a message, once its tier is on.
    """

    sessions: async_sessionmaker[AsyncSession]
    gateway: Gateway
    clock: Clock
    ids: IdFactory
    ticker: Ticker
    lease_clock: Clock
    rules: RulesBook
    events: EventLog
    runtime: GraphRuntime
    store: CheckpointStore
    broker: Broker | None = None
    faults: AgentFaults = NO_AGENT_FAULTS
    max_active_runs: int = DEFAULT_AGENT_MAX_ACTIVE_RUNS
    active_seconds: float = DEFAULT_AGENT_ACTIVE_SECONDS
    analytics_sessions: async_sessionmaker[AsyncSession] | None = None
    guard_flag_threshold: float = DEFAULT_GUARD_FLAG_THRESHOLD


@dataclass(frozen=True, slots=True)
class ClaimedRun:
    """A run this process holds, with what executing it needs, read as the system.

    Attributes:
        run_id: The run.
        thread_id: Its conversation.
        principal: The asker.
        display_name: The asker's name.
        message: The asker's message.
        today: Business today for the run: the day it first started.
        page: The page the asker was on.
        summary: The conversation so far, summarised.
        last_turn: The conversation's previous turn.
        usage: What earlier segments spent (`calls`, `tokens_in`, `tokens_out`, `by_purpose`).
        budget: What the run may spend (`calls`, `tokens`).
        active_ms: Active time spent in earlier segments.
        sandbox: For a replay, the source run's recorded tool results.
    """

    run_id: uuid.UUID
    thread_id: uuid.UUID
    principal: Principal
    display_name: str
    message: str
    today: date
    page: PageContext | None
    summary: str
    last_turn: Turn | None
    usage: Mapping[str, Any]
    budget: Mapping[str, Any]
    active_ms: int
    sandbox: SandboxResults | None


class TurnHandle:
    """The handle of one run while it executes: its dependencies, its events and its spend.

    Every event it appends reads the run's row back: when the asker asked to cancel, or the run
    is no longer this process's (recovered elsewhere), the handle is cancelled and the runtime
    stops at its next step. Without a supervisor (`renew_lease`), the handle renews the run's
    lease as its events go by.

    Args:
        deps: The process's dependencies.
        run: The run.
        owner_id: The process holding it.
        renew_lease: Whether the handle renews the lease itself.
    """

    def __init__(
        self, deps: CopilotDeps, run: ClaimedRun, *, owner_id: str, renew_lease: bool = False
    ) -> None:
        self._deps = deps
        self._run = run
        self._owner_id = owner_id
        self._tools = ToolContext(
            sessions=deps.sessions,
            context=agent_context(run.principal, run.run_id),
            clock=deps.clock,
            ids=deps.ids,
            gateway=deps.gateway,
            rules=deps.rules,
            today=run.today,
            run_id=run.run_id,
            sandbox=run.sandbox,
            faults=deps.faults,
            analytics_sessions=deps.analytics_sessions,
        )
        self._budget = RunBudget(
            max_calls=int(run.budget.get("calls", START_BUDGET.calls)),
            max_tokens=int(run.budget.get("tokens", START_BUDGET.tokens)),
        )
        self._usage = Spend.of(run.usage)
        self._budget.calls = self._usage.calls
        self._budget.tokens = self._usage.tokens_in + self._usage.tokens_out
        self._active = ActiveTime(
            deps.ticker, limit_seconds=deps.active_seconds, spent_ms=run.active_ms
        )
        self._cancelled = False
        self.lost = False
        self._renew_at = deps.lease_clock.now() + HEARTBEAT if renew_lease else None

    @property
    def run_id(self) -> uuid.UUID:
        """The run."""
        return self._run.run_id

    @property
    def claimed(self) -> ClaimedRun:
        """The run as it was claimed."""
        return self._run

    @property
    def gateway(self) -> Gateway:
        """The model gateway."""
        return self._deps.gateway

    @property
    def guard_flag_threshold(self) -> float:
        """The guard model's score that flags the asker's message, once its tier is on."""
        return self._deps.guard_flag_threshold

    @property
    def tools(self) -> ToolContext:
        """The context of the run's tool calls."""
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
    def faults(self) -> AgentFaults:
        """Faults injected into the run."""
        return self._deps.faults

    @property
    def spend(self) -> "Spend":
        """What the run spent, earlier segments included."""
        return self._usage

    def cancel(self) -> None:
        """Ask the run to stop at its next step."""
        self._cancelled = True

    def lose(self) -> None:
        """Stop the run at its next step: it is no longer this process's."""
        self.lost = True
        self._cancelled = True

    def cancel_requested(self) -> bool:
        """Whether the run was asked to stop."""
        return self._cancelled

    @asynccontextmanager
    async def node(
        self, name: NodeName, *, task_id: str | None = None, specialist: Specialist | None = None
    ) -> AsyncIterator[StepRecord]:
        """Wrap one step with its events, acting out the faults injected for it."""
        await self.emit(
            RunEventType.NODE_STARTED, {"node": name, "task_id": task_id, "specialist": specialist}
        )
        if self.faults.crashes_in(name):
            raise SimulatedCrash(f"An injected crash in {name}.")
        if (delay := self.faults.delay_in(name)) > 0:
            await self._deps.ticker.sleep(delay)
        started = self._deps.ticker.monotonic()
        record = StepRecord()
        yield record
        ms = round((self._deps.ticker.monotonic() - started) * 1000)
        self._usage.add(record)
        await self.emit(
            RunEventType.NODE_COMPLETED,
            {
                "node": name,
                "task_id": task_id,
                "ms": ms,
                "calls": [asdict(call) for call in record.calls],
                "outcome": record.outcome,
                "cached": record.cached,
            },
        )

    async def emit(
        self,
        type: str,  # noqa: A002 - the event's type, as it is named on the wire
        data: Mapping[str, Any],
        *,
        sensitive: bool = False,
    ) -> int:
        """Append an event to the run's log, and read the run's cancel flag and owner back."""
        recorded = await self._deps.events.record(self.run_id, type, data, sensitive=sensitive)
        if recorded.stored:
            if recorded.owner_id != self._owner_id:
                self.lose()
            elif recorded.cancel_requested:
                self.cancel()
            await self._renew()
        return recorded.seq

    async def _renew(self) -> None:
        if self._renew_at is None or self._deps.lease_clock.now() < self._renew_at:
            return
        self._renew_at = self._deps.lease_clock.now() + HEARTBEAT
        held = await heartbeat(self._deps, self._owner_id, [self.run_id])
        if self.run_id not in held:
            self.lose()


@dataclass(slots=True)
class Spend:
    """What a run spent on chat calls, by purpose too, over all its segments.

    Attributes:
        calls: Chat calls made.
        tokens_in: Tokens sent.
        tokens_out: Tokens received.
        by_purpose: Calls and tokens by the calls' purpose.
    """

    calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    by_purpose: dict[str, dict[str, int]] | None = None

    @classmethod
    def of(cls, usage: Mapping[str, Any]) -> "Spend":
        """Return the spend kept in a run's `usage` column."""
        by_purpose = usage.get("by_purpose") or {}
        return cls(
            calls=int(usage.get("calls", 0)),
            tokens_in=int(usage.get("tokens_in", 0)),
            tokens_out=int(usage.get("tokens_out", 0)),
            by_purpose={str(key): dict(value) for key, value in by_purpose.items()},
        )

    def add(self, record: StepRecord) -> None:
        """Count a step's calls."""
        purposes = self.by_purpose if self.by_purpose is not None else {}
        for call in record.calls:
            self.calls += 1
            self.tokens_in += call.tokens_in
            self.tokens_out += call.tokens_out
            entry = purposes.setdefault(str(call.purpose), {"calls": 0, "tokens": 0})
            entry["calls"] += 1
            entry["tokens"] += call.tokens_in + call.tokens_out
        self.by_purpose = purposes

    def as_json(self) -> dict[str, Any]:
        """Return the spend as the run's `usage` column keeps it."""
        return {
            "calls": self.calls,
            "tokens_in": self.tokens_in,
            "tokens_out": self.tokens_out,
            "by_purpose": self.by_purpose or {},
        }


# Starting


async def start_thread(
    session: AsyncSession,
    principal: Principal,
    body: RunCreate,
    *,
    max_active_runs: int = DEFAULT_AGENT_MAX_ACTIVE_RUNS,
) -> ThreadStarted:
    """Start a conversation with its first run, queued.

    Args:
        session: The asker's transaction; the caller commits, then nudges the supervisor (or
            calls `execute_turn`).
        principal: The asker.
        body: The first message and the page it was asked on.
        max_active_runs: Runs executed at once, for the expected wait.

    Returns:
        The conversation and its first run.
    """
    thread = await new_thread(session, principal, body.message)
    run = await queue_run(session, principal, thread, body, max_active_runs=max_active_runs)
    return ThreadStarted(thread=thread_summary(thread, run.id), run=run)


async def start_run(
    session: AsyncSession,
    principal: Principal,
    thread_id: uuid.UUID,
    body: RunCreate,
    *,
    max_active_runs: int = DEFAULT_AGENT_MAX_ACTIVE_RUNS,
) -> Run:
    """Queue a follow-up turn in one of the asker's conversations.

    Args:
        session: The asker's transaction; the caller commits, then nudges the supervisor.
        principal: The asker.
        thread_id: The conversation.
        body: The message and the page it was asked on.
        max_active_runs: Runs executed at once, for the expected wait.

    Raises:
        NotFound: If the conversation is not the asker's.
        RunActive: If the conversation already has an open run.
    """
    thread = await own_thread(session, principal, thread_id, lock=True)
    return await queue_run(session, principal, thread, body, max_active_runs=max_active_runs)


async def queue_run(  # noqa: PLR0913 - the turn, and for a replay its source
    session: AsyncSession,
    principal: Principal,
    thread: AgentThreadRow,
    body: RunCreate,
    *,
    max_active_runs: int = DEFAULT_AGENT_MAX_ACTIVE_RUNS,
    sandbox_of: uuid.UUID | None = None,
    forked_from: str | None = None,
) -> Run:
    """Queue a run in a conversation, with the asker's message and its `run.queued`.

    Args:
        session: The asker's transaction.
        principal: The asker.
        thread: The conversation, the asker's.
        body: The message and the page it was asked on.
        max_active_runs: Runs executed at once, for the expected wait.
        sandbox_of: For a replay, the run it replays.
        forked_from: For a replay, the checkpoint it starts from.

    Raises:
        RunActive: If the conversation already has an open run.
    """
    now = session_clock(session).now()
    run = AgentRunRow(
        thread_id=thread.id,
        user_id=principal.user_id,
        status=RunStatus.QUEUED,
        outcome=None,
        message=body.message,
        page_context=body.page.model_dump(mode="json") if body.page is not None else None,
        route=None,
        budget={"calls": START_BUDGET.calls, "tokens": START_BUDGET.tokens},
        usage={},
        active_ms=0,
        owner_id=None,
        lease_expires_at=None,
        queued_at=now,
        started_at=None,
        ended_at=None,
        last_seq=0,
        cancel_requested=False,
        error_code=None,
        sandbox_of=sandbox_of,
        forked_from=forked_from,
    )
    session.add(run)
    try:
        async with session.begin_nested():
            await session.flush()
    except IntegrityError as exc:
        if violated_constraint(exc) == OPEN_RUN_INDEX:
            raise RunActive("The conversation still has an open run; wait for it.") from exc
        raise
    session.add(
        AgentMessageRow(
            id=session_ids(session).new(),
            created_at=now,
            thread_id=thread.id,
            run_id=run.id,
            user_id=principal.user_id,
            role=ChatRole.USER,
            content=body.message,
        )
    )
    thread.last_run_at = now
    await session.flush()
    await announce_queued(session, run.id, max_active_runs, at=now)
    return await run_body(session, run.id)


async def announce_queued(
    session: AsyncSession, run_id: uuid.UUID, max_active_runs: int, *, at: datetime
) -> int:
    """Append `run.queued` with the run's place and expected wait, in the session's transaction.

    Returns:
        The run's place.
    """
    position = await queue_position(session, run_id) or 1
    wait = wait_seconds(position, await median_active_ms(session), max_active_runs)
    data = stored_data(RunEventType.RUN_QUEUED, {"position": position, "wait_seconds": wait}, at)
    await append_event_row(session, run_id, RunEventType.RUN_QUEUED, data, at=at)
    return position


async def median_active_ms(session: AsyncSession) -> float | None:
    """Return the median active time of the last 20 completed runs, or `None` with fewer than 5."""
    async with system_role(session):
        recent = (
            await session.scalars(
                select(AgentRunRow.active_ms)
                .where(AgentRunRow.status == RunStatus.COMPLETED)
                .order_by(AgentRunRow.ended_at.desc(), AgentRunRow.id.desc())
                .limit(WAIT_SAMPLE)
            )
        ).all()
    return statistics.median(recent) if len(recent) >= WAIT_MIN_SAMPLE else None


def wait_seconds(position: int, median_ms: float | None, max_active_runs: int) -> int:
    """Return the expected wait of a queued run: its place times a run's time, over the slots."""
    each = median_ms / 1000 if median_ms is not None else DEFAULT_RUN_SECONDS
    return math.ceil(position * each / max(max_active_runs, 1))


# The asker's controls


async def cancel_run(session: AsyncSession, principal: Principal, run_id: uuid.UUID) -> Run:
    """Cancel one of the asker's runs.

    A queued run is cancelled at once; a run waiting for decisions or interrupted, with its
    proposed actions and their approvals; an executing run stops at its next step or sentence.

    Raises:
        NotFound: If the run is not the asker's.
        RunFinished: If it has ended.
    """
    run = await _own_run(session, principal, run_id)
    if run.status in ENDED_STATUSES:
        raise RunFinished(f"The run is {run.status}.")
    now = session_clock(session).now()
    if not await cancel_run_rows(session, run_id, now):
        await session.execute(
            update(AgentRunRow)
            .where(AgentRunRow.id == run_id)
            .values(cancel_requested=True, updated_at=now, version=AgentRunRow.version + 1),
            execution_options={"synchronize_session": False},
        )
    await audit.record(
        session,
        action="agent_run.cancelled",
        entity_type="agent_run",
        entity_id=run_id,
        before={"status": run.status},
        after={"cancel_requested": True},
    )
    return await run_body(session, run_id)


async def resume_run(
    session: AsyncSession,
    principal: Principal,
    run_id: uuid.UUID,
    *,
    max_active_runs: int = DEFAULT_AGENT_MAX_ACTIVE_RUNS,
) -> Run:
    """Queue an interrupted run of the asker's again; it goes on from its last checkpoint.

    Raises:
        NotFound: If the run is not the asker's.
        RunNotInterrupted: If it was not interrupted.
    """
    run = await _own_run(session, principal, run_id)
    if run.status is not RunStatus.INTERRUPTED:
        raise RunNotInterrupted(f"The run is {run.status}; only an interrupted run resumes.")
    now = session_clock(session).now()
    await session.execute(
        update(AgentRunRow)
        .where(AgentRunRow.id == run_id)
        .values(
            status=RunStatus.QUEUED,
            queued_at=now,
            cancel_requested=False,
            updated_at=now,
            version=AgentRunRow.version + 1,
        ),
        execution_options={"synchronize_session": False},
    )
    await announce_queued(session, run_id, max_active_runs, at=now)
    await audit.record(
        session,
        action="agent_run.resumed",
        entity_type="agent_run",
        entity_id=run_id,
        before={"status": RunStatus.INTERRUPTED},
        after={"status": RunStatus.QUEUED},
    )
    return await run_body(session, run_id)


async def give_feedback(
    session: AsyncSession, principal: Principal, run_id: uuid.UUID, body: RunFeedbackIn
) -> RunFeedback:
    """Keep the asker's feedback on a finished run, replacing any earlier, with `feedback.recorded`.

    Raises:
        NotFound: If the run is not the asker's.
        RunActive: If it has not finished.
    """
    run = await _own_run(session, principal, run_id)
    if run.status not in ENDED_STATUSES:
        raise RunActive("The run has not finished; give feedback once it has.")
    tags = [str(tag) for tag in body.tags]
    feedback = await session.scalar(
        select(AgentFeedbackRow).where(
            AgentFeedbackRow.run_id == run_id, AgentFeedbackRow.user_id == principal.user_id
        )
    )
    if feedback is None:
        feedback = AgentFeedbackRow(
            run_id=run_id,
            user_id=principal.user_id,
            rating=body.rating,
            tags=tags,
            comment=body.comment,
        )
        session.add(feedback)
    else:
        feedback.rating = body.rating
        feedback.tags = tags
        feedback.comment = body.comment
    await session.flush()
    now = session_clock(session).now()
    data = stored_data(RunEventType.FEEDBACK_RECORDED, {"rating": body.rating}, now)
    await append_event_row(session, run_id, RunEventType.FEEDBACK_RECORDED, data, at=now)
    return RunFeedback(
        run_id=run_id,
        rating=feedback.rating,
        tags=list(feedback.tags),
        comment=feedback.comment,
        updated_at=feedback.updated_at,
    )


async def _own_run(session: AsyncSession, principal: Principal, run_id: uuid.UUID) -> AgentRunRow:
    """The asker's run, locked; an admin, who may read it, gets 404 too."""
    run = await session.scalar(
        select(AgentRunRow)
        .where(AgentRunRow.id == run_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if run is None or run.user_id != principal.user_id:
        raise NotFound(f"There is no run {run_id} of yours.")
    return run


async def list_runs(  # noqa: PLR0913 - the listing's filters and page
    session: AsyncSession,
    principal: Principal,
    *,
    status: RunStatus | None,
    outcome: RunOutcome | None,
    user_id: uuid.UUID | None,
    cursor: str | None,
    limit: int,
) -> tuple[list[CopilotRunSummary], str | None]:
    """Return runs, newest first: the caller's own, or for an admin everyone's (or one person's).

    Raises:
        Forbidden: If someone but an admin filters by person, even by themselves.
    """
    if user_id is not None and principal.role is not Role.ADMIN:
        raise Forbidden(ADMINS_ONLY)
    query = select(AgentRunRow)
    if principal.role is not Role.ADMIN:
        query = query.where(AgentRunRow.user_id == principal.user_id)
    if user_id is not None:
        query = query.where(AgentRunRow.user_id == user_id)
    if status is not None:
        query = query.where(AgentRunRow.status == status)
    if outcome is not None:
        query = query.where(AgentRunRow.outcome == outcome.value)
    if cursor is not None:
        created, after = decode_cursor(cursor, RUNS_LISTING, (key_text, key_uuid))
        last = datetime.fromisoformat(created)
        query = query.where(
            or_(
                AgentRunRow.created_at < last,
                and_(AgentRunRow.created_at == last, AgentRunRow.id < after),
            )
        )
    query = query.order_by(AgentRunRow.created_at.desc(), AgentRunRow.id.desc()).limit(limit + 1)
    rows = (await session.scalars(query)).all()
    page, next_cursor = page_of(
        rows, limit, RUNS_LISTING, lambda row: (row.created_at.isoformat(), str(row.id))
    )
    return await run_summaries(session, page), next_cursor


# Executing


async def execute_turn(deps: CopilotDeps, run_id: uuid.UUID) -> Outcome:
    """Execute a queued run to its next stop, without the supervisor.

    The run is claimed for a one-off owner, and its lease is renewed as its events go by.

    Args:
        deps: The process's dependencies.
        run_id: The queued run.

    Returns:
        Where it stopped.

    Raises:
        NotFound: If no such run is queued.
        Exception: Whatever made the run fail, after the run was marked failed.
    """
    owner_id = f"turn:{secrets.token_hex(8)}"
    if run_id not in await claim_runs(deps, owner_id, limit=1, only=run_id):
        raise NotFound("There is no such run waiting to execute.")
    return await run_claimed(deps, run_id, owner_id=owner_id, renew_lease=True)


async def run_claimed(
    deps: CopilotDeps,
    run_id: uuid.UUID,
    *,
    owner_id: str,
    renew_lease: bool = False,
    on_handle: Callable[[TurnHandle], None] | None = None,
) -> Outcome:
    """Execute a run this process has claimed, and store where it stopped.

    A run with a checkpoint resumes from it (after decisions, a recovery or for a replay);
    otherwise it starts from its message. A failure marks the run `failed` and is raised again;
    an injected crash (`SimulatedCrash`) and a cancelled task leave the run as it is, for
    recovery to find.

    Args:
        deps: The process's dependencies.
        run_id: The run, `running` under `owner_id`.
        owner_id: The process holding it.
        renew_lease: Whether the run's handle renews its lease (no supervisor beats for it).
        on_handle: Told of the run's handle once it exists, so a supervisor can cancel it.

    Returns:
        Where it stopped.
    """
    handle: TurnHandle | None = None
    # The run's id is its trace's id: a resumed run's segments are one trace.
    with root_span("copilot.run", trace_id=run_id, **{"verve.run_id": str(run_id)}) as traced:
        try:
            await deps.store.open()
            claimed = await _load(deps, run_id)
            traced.set(**{"verve.thread_id": str(claimed.thread_id)})
            handle = TurnHandle(deps, claimed, owner_id=owner_id, renew_lease=renew_lease)
            if on_handle is not None:
                on_handle(handle)
            resumed = await deps.store.latest(run_id) is not None
            await handle.emit(RunEventType.RUN_STARTED, {"resumed": resumed})
            handle.active.start()
            if resumed:
                outcome = await deps.runtime.resume(handle)
            else:
                outcome = await deps.runtime.start(handle, initial_state(claimed))
            handle.active.stop()
        except Exception:
            log.exception("copilot_run_failed", run_id=str(run_id))
            traced.set(**{"verve.status": RunStatus.FAILED.value})
            metrics().copilot_run(RunStatus.FAILED.value)
            await _fail(deps, run_id, owner_id, handle)
            raise
        await _settle(deps, handle, outcome, owner_id)
        status = _status_of(outcome).value
        traced.set(**{"verve.status": status})
        metrics().copilot_run(status)
    return outcome


def _status_of(outcome: Outcome) -> RunStatus:
    """The status a run stops in, for its span."""
    match outcome:
        case Finished():
            return RunStatus.COMPLETED
        case Interrupted():
            return RunStatus.WAITING_APPROVAL
        case Cancelled():
            return RunStatus.CANCELLED


def initial_state(run: ClaimedRun) -> CopilotState:
    """Return the state a run starts from."""
    principal = run.principal
    return CopilotState(
        run_id=run.run_id,
        thread_id=run.thread_id,
        user=Asker(
            user_id=principal.user_id,
            employee_id=principal.employee_id,
            role=principal.role,
            display_name=run.display_name,
        ),
        today=run.today,
        page=run.page,
        message=run.message,
        summary=run.summary,
        last_turn=run.last_turn,
        usage=RunUsage(budget_calls=START_BUDGET.calls, budget_tokens=START_BUDGET.tokens),
        sandbox=run.sandbox is not None,
    )


async def _load(deps: CopilotDeps, run_id: uuid.UUID) -> ClaimedRun:
    """Read what executing a run needs, as the system."""
    async with transaction(deps.sessions, system_context(SYSTEM_REASON)) as session:
        run = await session.get(AgentRunRow, run_id)
        if run is None:
            raise LookupError(f"There is no run {run_id}.")
        user = await session.get(User, run.user_id)
        if user is None or not user.is_active:
            raise PermissionError("The run's asker cannot sign in any more.")
        employee = await session.get(Employee, user.employee_id) if user.employee_id else None
        summary, last_turn = await turn_context(session, run.thread_id)
        sandbox = (
            await recorded_results(session, run.sandbox_of, viewer_id=run.user_id)
            if run.sandbox_of is not None
            else None
        )
    started = run.started_at or deps.clock.now()
    return ClaimedRun(
        run_id=run.id,
        thread_id=run.thread_id,
        principal=Principal(user_id=user.id, employee_id=user.employee_id, role=user.role),
        display_name=(
            full_name(employee.first_name, employee.last_name)
            if employee is not None
            else user.email
        ),
        message=run.message,
        today=started.astimezone(COMPANY_TZ).date(),
        page=PageContext.model_validate(run.page_context) if run.page_context else None,
        summary=summary,
        last_turn=last_turn,
        usage=run.usage,
        budget=run.budget,
        active_ms=run.active_ms,
        sandbox=sandbox,
    )


async def _settle(deps: CopilotDeps, handle: TurnHandle, outcome: Outcome, owner_id: str) -> None:
    """Store where a run stopped, unless the run is no longer this process's."""
    now = deps.clock.now()
    run_id = handle.run_id
    async with transaction(deps.sessions, system_context(SYSTEM_REASON)) as session:
        user_id = await _release(session, handle, owner_id, now, _stopped(outcome, now))
        if user_id is None:
            return
        log_event = deps.events
        match outcome:
            case Finished(state=state):
                answer = " ".join(sentence.text for sentence in state.answer)
                await record_turn(session, run_id, answer, now=now)
                await log_event.append_in(
                    session,
                    run_id,
                    RunEventType.RUN_COMPLETED,
                    {
                        "outcome": state.outcome or RunOutcome.ANSWERED,
                        "usage": _usage(handle),
                        "notices": state.notices,
                    },
                )
            case Interrupted(proposal_ids=ids):
                cards = await cards_for(session, run_id, only=ids)
                await log_event.append_in(
                    session,
                    run_id,
                    RunEventType.APPROVAL_REQUIRED,
                    {"actions": cards},
                    sensitive=hides_pay(cards),
                )
            case Cancelled():
                await close_proposed(session, run_id, now, cancelled=True)
                await log_event.append_in(session, run_id, RunEventType.RUN_CANCELLED, {})
    await deps.events.publish(user_id, run_id)


def _stopped(outcome: Outcome, now: datetime) -> dict[str, Any]:
    """The run's columns where it stopped."""
    match outcome:
        case Finished(state=state):
            return {
                "status": RunStatus.COMPLETED,
                "outcome": (state.outcome or RunOutcome.ANSWERED).value,
                "route": state.route.model_dump(mode="json") if state.route else None,
                "ended_at": now,
            }
        case Interrupted():
            return {"status": RunStatus.WAITING_APPROVAL}
        case Cancelled():
            return {"status": RunStatus.CANCELLED, "ended_at": now}


async def _fail(
    deps: CopilotDeps, run_id: uuid.UUID, owner_id: str, handle: TurnHandle | None
) -> None:
    """Mark a run failed with `internal`, unless it is no longer this process's."""
    now = deps.clock.now()
    try:
        async with transaction(deps.sessions, system_context(SYSTEM_REASON)) as session:
            values = {"status": RunStatus.FAILED, "error_code": INTERNAL, "ended_at": now}
            user_id = await _release(session, handle, owner_id, now, values, run_id=run_id)
            if user_id is None:
                return
            await deps.events.append_in(
                session,
                run_id,
                RunEventType.RUN_FAILED,
                {"code": INTERNAL, "message": FAILED_MESSAGE},
            )
    except Exception:
        log.exception("copilot_run_not_marked_failed", run_id=str(run_id))
        return
    await deps.events.publish(user_id, run_id)


async def _release(  # noqa: PLR0913 - the run, its holder, when, and what changes
    session: AsyncSession,
    handle: TurnHandle | None,
    owner_id: str,
    now: datetime,
    values: Mapping[str, Any],
    *,
    run_id: uuid.UUID | None = None,
) -> uuid.UUID | None:
    """Let go of a run this process holds, storing its segment's spend; `None` if not held."""
    target = run_id if run_id is not None else cast("TurnHandle", handle).run_id
    spent: dict[str, Any] = {}
    if handle is not None:
        handle.active.stop()
        spent = {
            "usage": handle.spend.as_json(),
            "budget": {"calls": handle.budget.max_calls, "tokens": handle.budget.max_tokens},
            "active_ms": handle.active.active_ms,
        }
    return await session.scalar(
        update(AgentRunRow)
        .where(
            AgentRunRow.id == target,
            AgentRunRow.owner_id == owner_id,
            AgentRunRow.status == RunStatus.RUNNING,
        )
        .values(
            **spent,
            **values,
            owner_id=None,
            lease_expires_at=None,
            updated_at=now,
            version=AgentRunRow.version + 1,
        )
        .returning(AgentRunRow.user_id),
        execution_options={"synchronize_session": False},
    )


def _usage(handle: TurnHandle) -> RunUsage:
    spend = handle.spend
    return RunUsage(
        calls=spend.calls,
        tokens_in=spend.tokens_in,
        tokens_out=spend.tokens_out,
        active_ms=handle.active.active_ms,
        budget_calls=handle.budget.max_calls,
        budget_tokens=handle.budget.max_tokens,
    )


# Claims, leases and recovery


async def claim_runs(
    deps: CopilotDeps, owner_id: str, *, limit: int, only: uuid.UUID | None = None
) -> list[uuid.UUID]:
    """Claim up to `limit` queued runs, oldest first, for `owner_id`, skipping locked ones.

    Returns:
        The runs claimed, now `running` with a lease 30 seconds ahead in real time.
    """
    if limit <= 0:
        return []
    pick = (
        select(AgentRunRow.id)
        .where(AgentRunRow.status == RunStatus.QUEUED)
        .order_by(AgentRunRow.queued_at, AgentRunRow.id)
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    if only is not None:
        pick = pick.where(AgentRunRow.id == only)
    now = deps.clock.now()
    async with transaction(deps.sessions, system_context(SYSTEM_REASON)) as session:
        # Locked first, then updated: a locking subquery inside the update may be run again for
        # each row, and with SKIP LOCKED each run returns fresh rows, past the limit.
        picked = list(await session.scalars(pick))
        if not picked:
            return []
        claimed = await session.scalars(
            update(AgentRunRow)
            .where(AgentRunRow.id.in_(picked))
            .values(
                status=RunStatus.RUNNING,
                owner_id=owner_id[:OWNER_ID_MAX],
                lease_expires_at=deps.lease_clock.now() + LEASE,
                started_at=func.coalesce(AgentRunRow.started_at, now),
                updated_at=now,
                version=AgentRunRow.version + 1,
            )
            .returning(AgentRunRow.id),
            execution_options={"synchronize_session": False},
        )
        return sorted(claimed)


async def heartbeat(
    deps: CopilotDeps, owner_id: str, run_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, bool]:
    """Move the leases of the runs this process executes 30 seconds ahead, in real time.

    Returns:
        The runs still this process's, each with whether its asker asked it to stop.
    """
    if not run_ids:
        return {}
    async with transaction(deps.sessions, system_context(SYSTEM_REASON)) as session:
        held = await session.execute(
            update(AgentRunRow)
            .where(
                AgentRunRow.owner_id == owner_id,
                AgentRunRow.status == RunStatus.RUNNING,
                AgentRunRow.id.in_(run_ids),
            )
            .values(lease_expires_at=deps.lease_clock.now() + LEASE)
            .returning(AgentRunRow.id, AgentRunRow.cancel_requested),
            execution_options={"synchronize_session": False},
        )
        return dict(held.all())


async def recover_expired(sessions: async_sessionmaker[AsyncSession], lease_clock: Clock) -> int:
    """Mark the runs whose lease expired as interrupted, so their askers can resume them.

    Only `running` runs whose lease is past are taken (a live lease of another process is left
    alone); each gets `run.interrupted` and an audit row.

    Args:
        sessions: The app role's sessions; recovery runs as the system.
        lease_clock: Real time, which the leases are read against.

    Returns:
        How many runs were recovered.
    """
    expired = (
        select(AgentRunRow.id)
        .where(
            AgentRunRow.status == RunStatus.RUNNING,
            AgentRunRow.lease_expires_at < lease_clock.now(),
        )
        .order_by(AgentRunRow.id)
        .with_for_update(skip_locked=True)
    )
    async with transaction(sessions, system_context("copilot_recovery")) as session:
        now = session_clock(session).now()
        recovered = sorted(
            await session.scalars(
                update(AgentRunRow)
                .where(AgentRunRow.id.in_(expired.scalar_subquery()))
                .values(
                    status=RunStatus.INTERRUPTED,
                    owner_id=None,
                    lease_expires_at=None,
                    updated_at=now,
                    version=AgentRunRow.version + 1,
                )
                .returning(AgentRunRow.id),
                execution_options={"synchronize_session": False},
            )
        )
        for run_id in recovered:
            data = {"reason": InterruptReason.LEASE_EXPIRED, "resumable": True}
            await append_event_row(
                session,
                run_id,
                RunEventType.RUN_INTERRUPTED,
                stored_data(RunEventType.RUN_INTERRUPTED, data, now),
                at=now,
            )
            await audit.record(
                session,
                action="agent_run.interrupted",
                entity_type="agent_run",
                entity_id=run_id,
                before={"status": RunStatus.RUNNING},
                after={"status": RunStatus.INTERRUPTED, "reason": InterruptReason.LEASE_EXPIRED},
            )
    if recovered:
        log.info("copilot_runs_interrupted", runs=[str(run_id) for run_id in recovered])
    return len(recovered)


async def announce_positions(deps: CopilotDeps) -> int:
    """Send `run.queued` again to the queued runs whose place moved since they were told.

    Returns:
        How many runs were told.
    """
    async with transaction(deps.sessions, system_context(SYSTEM_REASON)) as session:
        queued = (
            await session.scalars(
                select(AgentRunRow.id)
                .where(AgentRunRow.status == RunStatus.QUEUED)
                .order_by(AgentRunRow.queued_at, AgentRunRow.id)
            )
        ).all()
        if not queued:
            return 0
        told = await _told_positions(session, queued)
        median = await median_active_ms(session)
    sent = 0
    for position, run_id in enumerate(queued, start=1):
        if told.get(run_id) == position:
            continue
        data = {
            "position": position,
            "wait_seconds": wait_seconds(position, median, deps.max_active_runs),
        }
        async with transaction(deps.sessions, system_context(SYSTEM_REASON)) as session:
            still = await session.scalar(
                select(AgentRunRow.user_id)
                .where(AgentRunRow.id == run_id, AgentRunRow.status == RunStatus.QUEUED)
                .with_for_update(skip_locked=True)
            )
            if still is None:
                continue
            await deps.events.append_in(session, run_id, RunEventType.RUN_QUEUED, data)
        await deps.events.publish(still, run_id)
        sent += 1
    return sent


async def _told_positions(
    session: AsyncSession, run_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, int]:
    """The place each run was last told since it last started (none if not told since)."""
    rows = await session.execute(
        select(AgentEventRow.run_id, AgentEventRow.type, AgentEventRow.data)
        .where(
            AgentEventRow.run_id.in_(run_ids),
            AgentEventRow.type.in_([RunEventType.RUN_QUEUED, RunEventType.RUN_STARTED]),
        )
        .order_by(AgentEventRow.run_id, AgentEventRow.seq)
    )
    told: dict[uuid.UUID, int] = {}
    for run_id, type_, data in rows.all():
        if type_ is RunEventType.RUN_STARTED:
            told.pop(run_id, None)
        else:
            told[run_id] = int(data["position"])
    return told


class RunSupervisor:
    """Claims queued runs and executes them, one process's share at a time.

    Three loops run on the ticker: claiming (every second, or at once when nudged; it also
    re-sends `run.queued` to runs whose place moved, at most every 5 seconds), heartbeats (every
    10 seconds) and recovery (every 15 seconds). An injected crash in a run stops the whole
    supervisor, as a crash of the process would.

    Args:
        deps: The process's dependencies.
        owner_id: This process's name on the runs it holds, `api:<host>:<pid>:<boot>`.
    """

    def __init__(self, deps: CopilotDeps, *, owner_id: str) -> None:
        self._deps = deps
        self.owner_id = owner_id
        self._running = False
        self._loops: list[asyncio.Task[None]] = []
        self._executing: dict[uuid.UUID, asyncio.Task[None]] = {}
        self._handles: dict[uuid.UUID, TurnHandle] = {}
        self._wake = asyncio.Event()
        self._announced_at: float | None = None
        self.crashed: SimulatedCrash | None = None

    @property
    def running(self) -> bool:
        """Whether the supervisor is started."""
        return self._running

    @property
    def executing(self) -> frozenset[uuid.UUID]:
        """The runs it executes now."""
        return frozenset(self._executing)

    async def start(self) -> None:
        """Start claiming, beating and recovering; nothing happens when it runs already."""
        if self._running:
            return
        await self._deps.store.open()
        self._running = True
        self.crashed = None
        self._loops = [
            asyncio.create_task(self._every(CLAIM_SECONDS, self._claim_round, wakes=True)),
            asyncio.create_task(self._every(HEARTBEAT_SECONDS, self.heartbeat)),
            asyncio.create_task(self._every(RECOVERY_SECONDS, self.recover)),
        ]

    async def stop(self) -> None:
        """Stop at once, finishing nothing: the runs it holds are recovered later."""
        tasks = self._halt()
        await asyncio.gather(*tasks, return_exceptions=True)

    def nudge(self) -> None:
        """Look for queued runs now rather than at the next tick."""
        self._wake.set()

    async def claim(self) -> list[uuid.UUID]:
        """Claim as many queued runs as there are free slots, and start executing each."""
        if not self._running:
            return []
        free = self._deps.max_active_runs - len(self._executing)
        claimed = await claim_runs(self._deps, self.owner_id, limit=free)
        for run_id in claimed:
            self._executing[run_id] = asyncio.create_task(self._execute(run_id))
        return claimed

    async def heartbeat(self) -> int:
        """Renew the leases of the runs it executes; stop those no longer its own.

        Returns:
            How many leases were renewed.
        """
        held = await heartbeat(self._deps, self.owner_id, list(self._executing))
        for run_id, handle in list(self._handles.items()):
            if run_id not in held:
                handle.lose()
            elif held[run_id]:
                handle.cancel()
        return len(held)

    async def recover(self) -> int:
        """Mark the runs whose lease expired as interrupted."""
        return await recover_expired(self._deps.sessions, self._deps.lease_clock)

    async def drain(self) -> None:
        """Wait until the runs it executes now have stopped (for tests and the eval runner)."""
        while self._executing:
            await asyncio.gather(*self._executing.values(), return_exceptions=True)

    async def _claim_round(self) -> None:
        await self.claim()
        now = self._deps.ticker.monotonic()
        if self._announced_at is None or now - self._announced_at >= ANNOUNCE_SECONDS:
            self._announced_at = now
            await announce_positions(self._deps)

    async def _execute(self, run_id: uuid.UUID) -> None:
        try:
            await run_claimed(
                self._deps,
                run_id,
                owner_id=self.owner_id,
                on_handle=lambda handle: self._handles.__setitem__(run_id, handle),
            )
        except SimulatedCrash as crash:
            self.crashed = crash
            self._halt()
        except Exception:  # noqa: BLE001 - `run_claimed` logged it and marked the run failed
            return
        finally:
            self._executing.pop(run_id, None)
            self._handles.pop(run_id, None)
            self.nudge()

    def _halt(self) -> list[asyncio.Task[None]]:
        """Stop the loops and the runs, as the process stopping would; return their tasks."""
        self._running = False
        current = asyncio.current_task()
        tasks = [task for task in (*self._loops, *self._executing.values()) if task is not current]
        for task in tasks:
            task.cancel()
        self._loops = []
        return tasks

    async def _every(
        self, seconds: float, step: Callable[[], Awaitable[object]], *, wakes: bool = False
    ) -> None:
        while self._running:
            try:
                await step()
            except Exception as exc:  # noqa: BLE001 - a step that fails is tried again later
                log.warning("copilot_supervisor_step_failed", step=step.__name__, error=str(exc))
            await self._pause(seconds, wakes=wakes)

    async def _pause(self, seconds: float, *, wakes: bool) -> None:
        if not wakes:
            await self._deps.ticker.sleep(seconds)
            return
        sleeper = asyncio.ensure_future(self._deps.ticker.sleep(seconds))
        woken = asyncio.ensure_future(self._wake.wait())
        try:
            await asyncio.wait({sleeper, woken}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            sleeper.cancel()
            woken.cancel()
            self._wake.clear()


@dataclass(frozen=True, slots=True)
class Copilot:
    """The assistant in one API process.

    It is also the approvals inbox's check of the asker's proposals (`AgentActionChecks`).

    Attributes:
        deps: What runs need.
        supervisor: Claims and executes queued runs.
    """

    deps: CopilotDeps
    supervisor: RunSupervisor

    async def aclose(self) -> None:
        """Close what the copilot opened (the checkpoint store's connections)."""
        await self.deps.store.aclose()

    async def before_inbox_decision(
        self, principal: Principal, action_id: uuid.UUID, *, approved: bool
    ) -> None:
        """Expire an overdue proposal, or send a changed preview to the card, before the inbox.

        Each is committed on its own, before the decision locks anything.

        Raises:
            ApprovalDecided: If the proposal expired.
            PreviewChanged: If its preview changed since it was shown.
        """
        deps = self.deps
        async with transaction(deps.sessions, system_context(SYSTEM_REASON)) as session:
            action = await session.get(AgentActionRow, action_id)
        if action is None or action.user_id != principal.user_id:
            return
        if await expire_if_overdue(deps.sessions, action.run_id, deps.clock.now()):
            raise ApprovalDecided("This proposed action expired; nothing older than a day runs.")
        if not approved or action.status is not ActionStatus.PROPOSED:
            return
        ctx = ToolContext(
            sessions=deps.sessions,
            context=agent_context(principal, action.run_id),
            clock=deps.clock,
            ids=deps.ids,
            gateway=deps.gateway,
            rules=deps.rules,
            today=deps.clock.today(),
            run_id=action.run_id,
            analytics_sessions=deps.analytics_sessions,
        )
        try:
            fresh = await recompute(ctx, action.tool, action.current_args)
        except ToolError:
            # The decision goes ahead; executing the action then reports the problem.
            return
        if fresh.preview_sha256 != action.preview_sha256:
            await send_new_previews(deps.sessions, action.run_id, {action.id: fresh})
            raise PreviewChanged(
                "The preview changed since it was shown; decide on the assistant's card, "
                "which shows the new one."
            )


def build_copilot(  # noqa: PLR0913 - keyword-only, one per dependency
    settings: Settings,
    *,
    sessions: async_sessionmaker[AsyncSession],
    gateway: Gateway,
    clock: Clock,
    ids: IdFactory,
    rules: RulesBook,
    broker: Broker | None,
    lease_clock: Clock,
    owner_id: str,
    analytics_sessions: async_sessionmaker[AsyncSession] | None = None,
) -> Copilot:
    """Build the copilot of an API process from its settings and its parts.

    Checkpoints go to the saver's tables on a pool of their own (the direct database URL when
    there is one); without a database URL nothing is checkpointed.

    Args:
        settings: The API's settings (the agent's limits and faults, the frozen clock, the
            guard's threshold).
        sessions: The app role's sessions.
        gateway: The model gateway (its ticker measures active time).
        clock: Business time.
        ids: New ids.
        rules: The payroll rules.
        broker: Tells streams that a run has new events.
        lease_clock: Real time for leases.
        owner_id: This process's name on the runs it holds.
        analytics_sessions: The sessions the analytics views are queried on, if any.
    """
    url = settings.database_url_direct or settings.database_url
    store: CheckpointStore = (
        PostgresCheckpointStore(url.get_secret_value())
        if url is not None
        else NullCheckpointStore()
    )
    deps = CopilotDeps(
        sessions=sessions,
        gateway=gateway,
        clock=clock,
        ids=ids,
        ticker=gateway.ticker,
        lease_clock=lease_clock,
        rules=rules,
        events=EventLog(clock, sessions=sessions, broker=broker),
        runtime=build_runtime(store, frozen=settings.clock_frozen),
        store=store,
        broker=broker,
        faults=settings.agent_faults,
        max_active_runs=settings.agent_max_active_runs,
        active_seconds=settings.agent_active_seconds,
        analytics_sessions=analytics_sessions,
        guard_flag_threshold=settings.guard_flag_threshold,
    )
    return Copilot(deps=deps, supervisor=RunSupervisor(deps, owner_id=owner_id))


def owner_id_for(host: str, pid: int, boot: str | None = None) -> str:
    """Return a process's owner id, `api:<host>:<pid>:<boot8>`, new at every start.

    Args:
        host: The host name (cut to 64 characters).
        pid: The process id.
        boot: Eight hex characters naming this start; random when omitted.
    """
    return f"api:{host[:OWNER_HOST_MAX]}:{pid}:{boot or secrets.token_hex(4)}"


def get_copilot(request: Request) -> Copilot:
    """FastAPI dependency returning the app's copilot.

    Raises:
        ServiceUnavailable: If the API has no database, and so no copilot.
    """
    copilot = cast("Copilot | None", getattr(request.app.state, "copilot", None))
    if copilot is None:
        raise ServiceUnavailable(UNAVAILABLE_MESSAGE)
    return copilot


CopilotDep = Annotated[Copilot, Depends(get_copilot)]
