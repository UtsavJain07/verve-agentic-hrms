"""The outbox relay: hands committed events to the job queue.

Services write events into `domain_events` in the same transaction as their change. The relay
wakes on the outbox's `NOTIFY` (and sweeps every few seconds anyway, in case a wake-up was
missed), claims a batch of unpublished events with `FOR UPDATE SKIP LOCKED`, defers one job per
consumer and event, and only then marks the events published.

The jobs are deferred through the queue's own connections, outside the claiming transaction. If
the relay stops between deferring and marking, the events stay unpublished and are deferred
again later: a consumer job may run twice, and consumers are idempotent. A job whose earlier copy
still waits in the queue is not deferred twice (its queueing lock refuses the copy).
"""

import asyncio
import contextlib
import uuid
from collections.abc import Awaitable, Callable, Sequence
from typing import Final

import procrastinate
import psycopg
import structlog
from procrastinate.exceptions import AlreadyEnqueued
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verve.core.context import system_context
from verve.core.db import libpq_url, transaction
from verve.jobs.app import CONSUMER_TASKS
from verve.modules.events.service import (
    ClaimedEvent,
    claim_unpublished,
    consumers_of,
    mark_failed,
    mark_published,
)

OUTBOX_CHANNEL: Final = "verve_outbox"
BATCH_SIZE: Final = 100
SWEEP_SECONDS: Final = 5.0
RECONNECT_SECONDS: Final = 2.0

log = structlog.get_logger(__name__)

type DeferredHook = Callable[[Sequence[uuid.UUID]], Awaitable[None]]


class Relay:
    """Moves events from the outbox to their consumers' jobs.

    Args:
        sessions: The session factory; the relay works as the system.
        job_app: The job queue, opened.
        listen_url: A direct database URL to `LISTEN` on; without it the relay only sweeps.
        batch_size: The most events claimed at once.
        sweep_seconds: How long the relay waits for a wake-up before it looks anyway.
        after_deferred: Called with the event ids once their jobs are deferred and before the
            events are marked published. Tests use it to stop the relay at that point.
    """

    def __init__(  # noqa: PLR0913 - the hook and timings are keyword-only
        self,
        sessions: async_sessionmaker[AsyncSession],
        job_app: procrastinate.App,
        *,
        listen_url: str | None = None,
        batch_size: int = BATCH_SIZE,
        sweep_seconds: float = SWEEP_SECONDS,
        after_deferred: DeferredHook | None = None,
    ) -> None:
        self._sessions = sessions
        self._job_app = job_app
        self._listen_url = libpq_url(listen_url) if listen_url else None
        self._batch_size = batch_size
        self._sweep_seconds = sweep_seconds
        self._after_deferred = after_deferred
        self._wake = asyncio.Event()

    async def relay_once(self) -> int:
        """Hand one batch of unpublished events to their consumers.

        Returns:
            How many events were published.
        """
        async with transaction(self._sessions, system_context("relay")) as session:
            claimed = await claim_unpublished(session, self._batch_size)
            deferred: list[uuid.UUID] = []
            for event in claimed:
                try:
                    await self._defer(event)
                except Exception as exc:  # noqa: BLE001 - one event's failure must not hold back the rest
                    # The event stays unpublished and is tried again at the next sweep.
                    log.warning("relay_defer_failed", event_id=str(event.id), error=str(exc))
                    await mark_failed(session, event.id, f"{type(exc).__name__}: {exc}")
                    continue
                deferred.append(event.id)
            if self._after_deferred is not None:
                await self._after_deferred(deferred)
            await mark_published(session, deferred)
        if deferred:
            log.info("events_relayed", count=len(deferred))
        return len(deferred)

    async def drain(self) -> int:
        """Relay batches until the outbox has nothing left to publish; return how many."""
        total = 0
        while (count := await self.relay_once()) > 0:
            total += count
            if count < self._batch_size:
                break
        return total

    async def _defer(self, event: ClaimedEvent) -> None:
        for consumer in consumers_of(event.topic):
            task = self._job_app.tasks[CONSUMER_TASKS[consumer]]
            with contextlib.suppress(AlreadyEnqueued):
                # A copy from an earlier attempt still waits in the queue and will do the work.
                await task.configure(queueing_lock=f"{consumer}:{event.id}").defer_async(
                    event_id=str(event.id)
                )

    async def run(self, stop: asyncio.Event) -> None:
        """Relay until `stop` is set: on every wake-up, and every few seconds anyway."""
        listener = asyncio.create_task(self._listen()) if self._listen_url else None
        try:
            while not stop.is_set():
                # Cleared before draining, so a wake-up that arrives meanwhile is not lost.
                self._wake.clear()
                try:
                    await self.drain()
                except Exception:
                    log.exception("relay_pass_failed")
                await _wait_any(self._wake, stop, self._sweep_seconds)
        finally:
            if listener is not None:
                listener.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await listener

    async def _listen(self) -> None:
        """Wake the relay on every outbox `NOTIFY`, reconnecting when the connection drops."""
        assert self._listen_url is not None  # noqa: S101 - only started with a URL
        while True:
            try:
                async with await psycopg.AsyncConnection.connect(
                    self._listen_url, autocommit=True
                ) as conn:
                    await conn.execute("LISTEN verve_outbox")
                    # Events committed while the relay was not listening are found by this pass.
                    self._wake.set()
                    async for _ in conn.notifies():
                        self._wake.set()
            except (psycopg.Error, OSError) as exc:
                # Only the kind of failure: a driver's message may carry the server's address.
                # The sweep keeps the relay going until the connection is back.
                log.warning("relay_listen_lost", error=type(exc).__name__)
            await asyncio.sleep(RECONNECT_SECONDS)


async def _wait_any(wake: asyncio.Event, stop: asyncio.Event, seconds: float) -> None:
    """Wait until either event is set, or `seconds` pass."""
    waiters = [asyncio.create_task(wake.wait()), asyncio.create_task(stop.wait())]
    try:
        await asyncio.wait(waiters, timeout=seconds, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for waiter in waiters:
            waiter.cancel()
        await asyncio.gather(*waiters, return_exceptions=True)
