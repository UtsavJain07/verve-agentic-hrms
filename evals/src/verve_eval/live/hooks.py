"""What a live run adds to a suite's run: pinned models, a usage sink, and a gate before each item.

The suites build their gateways with `run_gateway`, take their start from `run_started_at` and
pass each item through `item_gate()`. Outside a live run (`live_hooks` not entered) the gateway is
the process's own, the start is now and the gate lets every item through, so replay, fake and
record runs are unchanged. Inside one, the live runner's hooks pin each chat tier to its model,
wrap the default usage sink so the day ledger is replaced after every call, wait for the minute
window or stop the run before an item (`LiveStop`), keep each finished item's result rows in the
run's progress file, and give back the rows a stopped run already finished, so a resumed run skips
them; a resumed run keeps its first start, so its run id. `reports.write_run` adds the run's pins
and, for the headline run, its commit.
"""

import uuid
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Protocol

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verve.ai.llm.gateway import Gateway, gateway_from_settings
from verve.ai.llm.ledger import (
    CHAT_OPERATIONS,
    CallRecord,
    DatabaseUsageSink,
    MemoryUsageSink,
    UsageSink,
)
from verve.ai.llm.types import Tier
from verve.ai.quality.reports import ResultRow
from verve.core.config import LlmSettings
from verve.core.redis import RedisConnector
from verve_eval.live.ledger import Stop


class LiveStop(Exception):  # noqa: N818 - a stop, not an error: the run ends cleanly
    """The run stops before an item: a daily share or a run cap would be passed.

    Args:
        stop: Why, for which model, and when the run may resume.
    """

    def __init__(self, stop: Stop) -> None:
        super().__init__(f"{stop.reason}: {stop.model}: {stop.detail}")
        self.stop = stop


class ItemGate(Protocol):
    """What a suite asks the live run around each item."""

    def finished(self) -> Mapping[tuple[str, int], ResultRow]:
        """Return the rows a stopped run already finished, by item id and trial."""
        ...

    async def before(self, item_id: str) -> None:
        """Wait until the item may start.

        Raises:
            LiveStop: If starting it would pass a daily share or a run cap.
        """
        ...

    def after(self, rows: Sequence[ResultRow]) -> None:
        """Keep a finished item's rows in the run's progress."""
        ...


class OpenGate:
    """The gate outside a live run: nothing finished before, every item starts at once."""

    def finished(self) -> Mapping[tuple[str, int], ResultRow]:
        """Return no rows."""
        return {}

    async def before(self, item_id: str) -> None:
        """Let the item start."""

    def after(self, rows: Sequence[ResultRow]) -> None:
        """Keep nothing."""


class SeenModels:
    """A usage sink that also notes the chat models the calls reached, for each item's row.

    Args:
        inner: The sink every call is recorded in.
    """

    def __init__(self, inner: UsageSink) -> None:
        self.inner = inner
        self._seen: set[str] = set()

    async def record(self, call: CallRecord) -> None:
        """Note the call's chat model, then record it in the inner sink."""
        if call.model is not None and call.operation in CHAT_OPERATIONS:
            self._seen.add(call.model)
        await self.inner.record(call)

    async def chat_tokens(
        self, day: date, *, user_id: uuid.UUID | None = None, interactive_only: bool = False
    ) -> int:
        """Return the inner sink's count."""
        return await self.inner.chat_tokens(day, user_id=user_id, interactive_only=interactive_only)

    def take(self) -> list[str]:
        """Return the chat models reached since the last take, sorted, and forget them."""
        models = sorted(self._seen)
        self._seen.clear()
        return models


@dataclass(frozen=True, slots=True)
class LiveHooks:
    """A live run's additions to the suites' runs.

    Attributes:
        pins: The model each pinned tier calls.
        wrap_sink: Wraps the default usage sink with the run's day-ledger keeping.
        gate: The gate before each item.
        started_at: When the run first started (a resumed run keeps its first start, so its id).
        headline: Whether it is the headline run.
        code_commit: The commit a headline run measures.
        cassette_suite: The recordings a recording live run writes into; the suite's own when
            unset.
        gateways: Every gateway the run built, for the remaining-requests count.
        database_ready: Called with a suite database's owner URL once it is seeded and before
            any item runs (the planted harness changes it there); nothing when unset.
    """

    pins: Mapping[Tier, str]
    wrap_sink: Callable[[UsageSink], UsageSink]
    gate: ItemGate = field(default_factory=OpenGate)
    started_at: datetime | None = None
    headline: bool = False
    code_commit: str | None = None
    cassette_suite: str | None = None
    gateways: list[Gateway] = field(default_factory=list)
    database_ready: Callable[[str], Awaitable[None]] | None = None


_HOOKS: ContextVar[LiveHooks | None] = ContextVar("verve_eval_live_hooks", default=None)


@contextmanager
def live_hooks(hooks: LiveHooks) -> Iterator[LiveHooks]:
    """Apply a live run's hooks to every suite run inside the block."""
    token = _HOOKS.set(hooks)
    try:
        yield hooks
    finally:
        _HOOKS.reset(token)


def current_hooks() -> LiveHooks | None:
    """Return the live run's hooks, or `None` outside a live run."""
    return _HOOKS.get()


def item_gate() -> ItemGate:
    """Return the gate before each item: the live run's, else one that lets every item through."""
    hooks = _HOOKS.get()
    return OpenGate() if hooks is None else hooks.gate


def headline_run() -> bool:
    """Return whether this is the headline run: the one live run a frozen test split admits."""
    hooks = _HOOKS.get()
    return hooks is not None and hooks.headline


async def database_ready(owner_url: str) -> None:
    """Hand a seeded suite database to the run's hooks before any item runs; outside, nothing."""
    hooks = _HOOKS.get()
    if hooks is not None and hooks.database_ready is not None:
        await hooks.database_ready(owner_url)


def run_started_at() -> datetime:
    """Return when the run started: a live run's first start, else now."""
    hooks = _HOOKS.get()
    if hooks is not None and hooks.started_at is not None:
        return hooks.started_at
    return datetime.now(UTC)


def run_gateway(
    settings: LlmSettings,
    *,
    sessions: async_sessionmaker[AsyncSession] | None,
    redis: RedisConnector | None = None,
    sink: UsageSink | None = None,
) -> Gateway:
    """Return a suite run's gateway: the process's own, pinned and metered inside a live run.

    Args:
        settings: The run's gateway settings.
        sessions: The run's database sessions, if it has a database.
        redis: Where quotas are shared; `None` keeps them in this process.
        sink: Where the run reads its calls back from; the gateway's default when unset.
    """
    hooks = _HOOKS.get()
    if hooks is None:
        return gateway_from_settings(settings, sessions=sessions, redis=redis, sink=sink)
    default: UsageSink = sink or (
        MemoryUsageSink() if sessions is None else DatabaseUsageSink(sessions)
    )
    if hooks.cassette_suite is not None:
        settings = settings.model_copy(update={"llm_cassette_suite": hooks.cassette_suite})
    gateway = gateway_from_settings(
        settings, sessions=sessions, redis=redis, pins=hooks.pins, sink=hooks.wrap_sink(default)
    )
    hooks.gateways.append(gateway)
    return gateway
