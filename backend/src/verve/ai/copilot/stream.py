"""A run's event stream: the events after the client's last one, then each new one as it comes.

The stream starts after `Last-Event-ID` (else `?after=`, else from the first event), sends what
the log holds, then waits for the broker's `agent.run` event for the run (or a second of the
ticker) and sends what came since; the route adds a `: ping` comment every 15 seconds of
silence, so a run waiting for its asker's decision keeps its stream open. The stream ends after
a terminal event or 10 minutes; the client resumes from its last event. Every read is a
transaction of its own as the viewer, so row-level security applies to each, and a viewer other
than the run's asker sees pay details masked.
"""

import asyncio
import uuid
from collections.abc import AsyncIterator
from contextlib import aclosing, asynccontextmanager
from typing import Final

import structlog
from fastapi.sse import ServerSentEvent
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verve.ai.copilot.events import EventLog
from verve.ai.copilot.schemas import TERMINAL_EVENTS, server_sent
from verve.core.broker import AGENT_RUN_EVENT, Broker, BrokerUnavailableError
from verve.core.clock import Ticker
from verve.core.context import RequestContext
from verve.core.db import transaction

log = structlog.get_logger(__name__)

RETRY_MILLISECONDS: Final = 3000
POLL_SECONDS: Final = 1.0
STREAM_SECONDS: Final = 600.0


async def stream_events(  # noqa: PLR0913 - the reader, the run, and what wakes the stream
    sessions: async_sessionmaker[AsyncSession],
    context: RequestContext,
    event_log: EventLog,
    run_id: uuid.UUID,
    *,
    after: int,
    asker_id: uuid.UUID,
    broker: Broker | None,
    ticker: Ticker,
    lifetime: float = STREAM_SECONDS,
) -> AsyncIterator[ServerSentEvent]:
    """Yield the run's events after `after`, as server-sent events, until the run ends.

    Args:
        sessions: The app role's sessions; each read is a transaction as the viewer.
        context: The viewer's request context.
        event_log: The event log.
        run_id: The run, which the viewer may read.
        after: The last event the client has; 0 for all.
        asker_id: The run's asker, whose broker channel tells of the run's news.
        broker: Tells of the run's news; without one the stream reads every second.
        ticker: Measures the waits and the stream's lifetime.
        lifetime: Seconds before the stream ends anyway.
    """
    viewer = context.principal
    if viewer is None:  # pragma: no cover - a signed-in context always has a principal
        return
    yield ServerSentEvent(comment="connected", retry=RETRY_MILLISECONDS)
    deadline = ticker.monotonic() + lifetime
    last = after
    async with _news_of(broker, asker_id, run_id) as news:
        while True:
            news.clear()
            async with transaction(sessions, context) as session:
                events = await event_log.read_after(session, run_id, last, viewer=viewer)
            for event in events:
                last = event.seq
                yield server_sent(event)
                if event.type in TERMINAL_EVENTS:
                    return
            if ticker.monotonic() >= deadline:
                return
            await _wait(news, ticker, min(POLL_SECONDS, deadline - ticker.monotonic()))


@asynccontextmanager
async def _news_of(
    broker: Broker | None, asker_id: uuid.UUID, run_id: uuid.UUID
) -> AsyncIterator[asyncio.Event]:
    """Set an event whenever the broker tells of the run's news, while the stream lasts.

    A broker that cannot be reached is logged once; the stream then reads every second.
    """
    news = asyncio.Event()
    if broker is None:
        yield news
        return

    async def listen() -> None:
        try:
            async with aclosing(broker.subscribe(asker_id)) as published:
                async for event in published:
                    if event.type == AGENT_RUN_EVENT and event.id == run_id:
                        news.set()
        except BrokerUnavailableError as exc:
            log.warning("run_stream_broker_unavailable", run_id=str(run_id), error=str(exc))

    listener = asyncio.create_task(listen())
    try:
        yield news
    finally:
        # Not awaited: the stream may be closing because its own task was cancelled.
        listener.cancel()


async def _wait(news: asyncio.Event, ticker: Ticker, seconds: float) -> None:
    """Wait until the run has news, or `seconds` of the ticker have gone by."""
    if seconds <= 0 or news.is_set():
        return
    sleeper = asyncio.ensure_future(ticker.sleep(seconds))
    woken = asyncio.ensure_future(news.wait())
    try:
        await asyncio.wait({sleeper, woken}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        sleeper.cancel()
        woken.cancel()
