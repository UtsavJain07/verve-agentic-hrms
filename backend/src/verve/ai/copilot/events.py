"""The event log of runs: every event a run emits, numbered, and read back by its streams.

`append` numbers a run's events 1, 2, ... in the order they come and stores each in
`ai.agent_events` as the system, in a transaction of its own, before anyone is told of it; once
it is committed the broker tells the asker's open streams that the run has news (`agent.run`).
`read_after` returns the events after a number, which is how a stream resumes from
`Last-Event-ID`. A viewer other than the run's asker (an admin) sees pay details masked: the
summary of a pay tool's result, the sentences that cite pay, and pay citations, which are left
out.

A replay from a checkpoint answers its tool calls from the source run's log
(`recorded_results`): each `tool.called` with its `tool.returned`, by tool and arguments digest.

Without sessions the log is kept in memory, in this process, for tests of the graph's steps.
"""

import asyncio
import uuid
import weakref
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verve.ai.copilot.models import AgentEventRow, NumberedEvent, RunEventType, append_event_row
from verve.ai.copilot.schemas import RUN_EVENTS, RunEvent
from verve.ai.tools.base import (
    Provenance,
    ToolErrorKind,
    ToolFailure,
    ToolResult,
    args_sha256,
    canonical_sha256,
)
from verve.core.broker import AGENT_RUN_EVENT, Broker, BrokerEvent, BrokerUnavailableError
from verve.core.clock import Clock
from verve.core.context import system_context
from verve.core.db import transaction
from verve.core.rls import system_role
from verve.core.security import Principal

log = structlog.get_logger(__name__)

PUBLISH_TIMEOUT_SECONDS: Final = 2.0
HIDDEN_PAY: Final = "Pay details hidden"
HIDDEN_PAY_SENTENCE: Final = "A sentence about pay is hidden."
# The fields every event carries besides its data.
ENVELOPE: Final = frozenset({"type", "seq", "ts"})
SYSTEM_REASON: Final = "copilot_events"


@dataclass(frozen=True, slots=True)
class Recorded:
    """An appended event's number, and its run as the event was added.

    Attributes:
        seq: The event's number within the run.
        stored: Whether the log is stored (else kept in memory, with no run row to read).
        cancel_requested: Whether the asker asked the run to stop.
        owner_id: The process executing the run, if one is.
    """

    seq: int
    stored: bool
    cancel_requested: bool = False
    owner_id: str | None = None


class EventLog:
    """The events of every run, in order.

    Args:
        clock: Stamps each event.
        sessions: The app role's sessions; without them the log is kept in memory.
        broker: Tells the asker's open streams that a run has a new event.
    """

    def __init__(
        self,
        clock: Clock,
        *,
        sessions: async_sessionmaker[AsyncSession] | None = None,
        broker: Broker | None = None,
    ) -> None:
        self._clock = clock
        self._sessions = sessions
        self._broker = broker
        # One lock per run while someone appends to it: parallel tasks of a run append in turn.
        self._locks: weakref.WeakValueDictionary[uuid.UUID, asyncio.Lock] = (
            weakref.WeakValueDictionary()
        )
        self._memory: defaultdict[uuid.UUID, list[RunEvent]] = defaultdict(list)

    async def append(
        self,
        run_id: uuid.UUID,
        type: str,  # noqa: A002 - the event's type, as it is named on the wire
        data: Mapping[str, Any],
        *,
        sensitive: bool = False,
    ) -> int:
        """Append an event to a run's log, then tell the asker's streams.

        Args:
            run_id: The run.
            type: The event's type, such as `answer.delta`.
            data: The event's fields besides its type, number and time.
            sensitive: Whether it holds pay details, masked for anyone but the asker.

        Returns:
            The event's number within the run, from 1.

        Raises:
            pydantic.ValidationError: If the data does not fit the event's type.
            LookupError: If there is no such run.
        """
        return (await self.record(run_id, type, data, sensitive=sensitive)).seq

    async def record(
        self,
        run_id: uuid.UUID,
        type: str,  # noqa: A002 - the event's type, as it is named on the wire
        data: Mapping[str, Any],
        *,
        sensitive: bool = False,
    ) -> Recorded:
        """Append an event like `append`, and return the run's cancel flag and owner with it.

        Raises:
            pydantic.ValidationError: If the data does not fit the event's type.
            LookupError: If there is no such run.
        """
        lock = self._locks.get(run_id)
        if lock is None:
            lock = self._locks[run_id] = asyncio.Lock()
        async with lock:
            if self._sessions is None:
                return self._remember(run_id, type, data)
            async with transaction(self._sessions, system_context(SYSTEM_REASON)) as session:
                numbered = await self.append_in(session, run_id, type, data, sensitive=sensitive)
        await self.publish(numbered.user_id, run_id)
        return Recorded(
            seq=numbered.seq,
            stored=True,
            cancel_requested=numbered.cancel_requested,
            owner_id=numbered.owner_id,
        )

    async def append_in(
        self,
        session: AsyncSession,
        run_id: uuid.UUID,
        type: str,  # noqa: A002 - the event's type, as it is named on the wire
        data: Mapping[str, Any],
        *,
        sensitive: bool = False,
    ) -> NumberedEvent:
        """Append an event in the caller's transaction; the caller publishes after committing.

        Raises:
            pydantic.ValidationError: If the data does not fit the event's type.
            LookupError: If the session cannot see the run.
        """
        at = self._clock.now()
        stored = stored_data(type, data, at)
        return await append_event_row(
            session, run_id, RunEventType(type), stored, at=at, sensitive=sensitive
        )

    async def publish(self, user_id: uuid.UUID, run_id: uuid.UUID) -> None:
        """Tell the asker's open streams that the run has news; a failure is only logged."""
        if self._broker is None:
            return
        try:
            async with asyncio.timeout(PUBLISH_TIMEOUT_SECONDS):
                await self._broker.publish(user_id, BrokerEvent(AGENT_RUN_EVENT, run_id))
        except (TimeoutError, BrokerUnavailableError) as exc:
            log.warning(
                "broker_publish_failed",
                run_id=str(run_id),
                error="timed out" if isinstance(exc, TimeoutError) else str(exc),
            )

    async def read_after(
        self, session: AsyncSession, run_id: uuid.UUID, after_seq: int, *, viewer: Principal
    ) -> list[RunEvent]:
        """Return a run's events numbered after `after_seq`, in order.

        Args:
            session: The viewer's session (row-level security decides what it reads).
            run_id: The run.
            after_seq: The last event the viewer has; 0 for all.
            viewer: Who reads them; anyone but the asker sees pay details masked.
        """
        if self._sessions is None:
            return [event for event in self._memory.get(run_id, ()) if event.seq > after_seq]
        rows = await session.scalars(
            select(AgentEventRow)
            .where(AgentEventRow.run_id == run_id, AgentEventRow.seq > after_seq)
            .order_by(AgentEventRow.seq)
        )
        return [
            event
            for row in rows
            if (event := event_of(row, masked=row.sensitive and row.user_id != viewer.user_id))
            is not None
        ]

    def _remember(
        self,
        run_id: uuid.UUID,
        type: str,  # noqa: A002 - the event's type, as it is named on the wire
        data: Mapping[str, Any],
    ) -> Recorded:
        logged = self._memory[run_id]
        seq = len(logged) + 1
        event = {**data, "type": type, "seq": seq, "ts": self._clock.now()}
        logged.append(RUN_EVENTS.validate_python(event))
        return Recorded(seq=seq, stored=False)


def stored_data(
    type: str,  # noqa: A002 - the event's type, as it is named on the wire
    data: Mapping[str, Any],
    at: datetime,
) -> dict[str, Any]:
    """Return an event's data as stored: validated against its type, as JSON, without envelope.

    Raises:
        pydantic.ValidationError: If the data does not fit the event's type.
    """
    event = RUN_EVENTS.validate_python({**data, "type": type, "seq": 1, "ts": at})
    return event.model_dump(mode="json", exclude=set(ENVELOPE))


def event_of(row: AgentEventRow, *, masked: bool) -> RunEvent | None:
    """Return a stored event as it is sent: masked when it is, or `None` when masking drops it."""
    data = dict(row.data)
    if masked:
        match row.type:
            # A chart of pay is dropped whole, as its numbered sources are.
            case RunEventType.CITATION | RunEventType.CHART:
                return None
            case RunEventType.TOOL_RETURNED:
                data["summary"] = HIDDEN_PAY
            case RunEventType.ANSWER_DELTA:
                data["text"] = HIDDEN_PAY_SENTENCE
            case RunEventType.TOOL_CALLED:
                data["args"] = {}
            case RunEventType.APPROVAL_REQUIRED:
                data["actions"] = [masked_card(card) for card in data.get("actions", [])]
            case _:
                pass
    return RUN_EVENTS.validate_python({**data, "type": row.type, "seq": row.seq, "ts": row.at})


def masked_card(card: Mapping[str, Any]) -> dict[str, Any]:
    """Return an action card with its preview and arguments hidden, as JSON."""
    hidden = {"title": HIDDEN_PAY, "rows": [], "flags": [], "notes": []}
    return {**card, "preview": hidden, "args": {}}


@dataclass(frozen=True, slots=True)
class RecordedResults:
    """The tool results a run recorded, which a replay of it answers its tool calls from.

    Attributes:
        results: The results, by tool and arguments digest.
    """

    results: Mapping[tuple[str, str], ToolResult]

    def answer(self, tool: str, args_sha256: str) -> ToolResult | None:
        """Return the recorded result of this call, or `None` when the run never made it."""
        return self.results.get((tool, args_sha256))


async def recorded_results(
    session: AsyncSession, run_id: uuid.UUID, *, viewer_id: uuid.UUID
) -> RecordedResults:
    """Return a run's tool results as its log recorded them: each call with what it returned.

    A result holds what `tool.returned` kept (whether it gave data, its summary or its error);
    pay details are hidden from a viewer other than the run's asker, as on the stream. The
    first of two calls with the same tool and arguments answers both.

    Args:
        session: A session; the log is read as the system.
        run_id: The run replayed.
        viewer_id: Who the replay is for.
    """
    async with system_role(session):
        rows = (
            await session.scalars(
                select(AgentEventRow)
                .where(
                    AgentEventRow.run_id == run_id,
                    AgentEventRow.type.in_([RunEventType.TOOL_CALLED, RunEventType.TOOL_RETURNED]),
                )
                .order_by(AgentEventRow.seq)
            )
        ).all()
    called: dict[str, Mapping[str, Any]] = {}
    results: dict[tuple[str, str], ToolResult] = {}
    for row in rows:
        call_id = str(row.data.get("call_id"))
        if row.type is RunEventType.TOOL_CALLED:
            called[call_id] = row.data
            continue
        call = called.pop(call_id, None)
        if call is None:
            continue
        tool, args = str(call["tool"]), dict(call["args"])
        key = (tool, args_sha256(args))
        if key not in results:
            hidden = row.sensitive and row.user_id != viewer_id
            results[key] = _recorded(
                tool, args, row.data, sensitive=row.sensitive and not hidden, hidden=hidden
            )
    return RecordedResults(results)


def _recorded(
    tool: str,
    args: dict[str, Any],
    returned: Mapping[str, Any],
    *,
    sensitive: bool,
    hidden: bool,
) -> ToolResult:
    """Return the result a `tool.returned` event recorded."""
    summary = HIDDEN_PAY if hidden else str(returned.get("summary", ""))
    provenance = Provenance(
        tool=tool,
        args_sha256=args_sha256(args),
        result_sha256=canonical_sha256({"summary": summary}),
    )
    if returned.get("ok"):
        return ToolResult(
            tool=tool, args=args, ok=True, text=summary, provenance=provenance, sensitive=sensitive
        )
    failure = ToolFailure(
        kind=ToolErrorKind.DOMAIN, message=str(returned.get("error") or summary or tool)
    )
    return ToolResult(
        tool=tool, args=args, ok=False, text=failure.message, provenance=provenance, error=failure
    )
