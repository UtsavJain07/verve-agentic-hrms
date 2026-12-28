"""Observed values: what the gauges read when metrics are collected.

The API reports its connection pools (main and AI), what each model has left today and whether
its breaker is open, all read from the app's state as the scrape happens, and the approvals
waiting, counted as the system at most every 30 seconds. The worker reports its jobs waiting and
running by queue, and the domain events not yet relayed, counted at most every 15 seconds. A
count that fails (the database is down) keeps its last value; the scrape still answers.

The pools, the gateway and the sessions are read through their attributes, so this module needs
nothing beyond the core. It loads only while metrics are on.
"""

import asyncio
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, Final

import structlog
from opentelemetry.metrics import CallbackOptions, Observation

from verve.core.context import system_context
from verve.core.db import transaction

APPROVALS_FRESH_SECONDS: Final = 30.0
WORKER_COUNTS_FRESH_SECONDS: Final = 15.0
# How long a scrape waits for a count before it answers with the last one.
COUNT_TIMEOUT_SECONDS: Final = 5.0
SYSTEM_REASON: Final = "metrics"
APPROVALS_SQL: Final = "SELECT count(*) FROM app.approvals WHERE status = 'pending'"
JOBS_SQL: Final = (
    "SELECT queue_name, status::text, count(*) FROM procrastinate.procrastinate_jobs "
    "WHERE status IN ('todo', 'doing') GROUP BY queue_name, status"
)
OUTBOX_SQL: Final = "SELECT count(*) FROM app.domain_events WHERE published_at IS NULL"
POOLS: Final = (("main", "engine"), ("ai", "ai_engine"))
BREAKER_OPEN: Final = "open"

log = structlog.get_logger(__name__)


@dataclass(slots=True)
class Cached[T]:
    """A counted value and when it was counted (a monotonic reading); `None` until then."""

    value: T | None = None
    at: float | None = None

    def stale(self, now: float, fresh_seconds: float) -> bool:
        """Whether the value is missing or older than `fresh_seconds`."""
        return self.at is None or now - self.at >= fresh_seconds


class Collectors:
    """What the observed gauges read, and the counts behind them.

    Args:
        ticker: A monotonic clock, for the counts' freshness.
    """

    def __init__(self, ticker: Callable[[], float] = time.monotonic) -> None:
        self._ticker = ticker
        self.state: Any = None
        self.approvals: Cached[int] = Cached()
        self.jobs: Cached[dict[tuple[str, str], int]] = Cached()
        self.outbox: Cached[int] = Cached()
        self._failing: set[str] = set()

    # Refreshing, before a scrape renders.

    async def refresh_api(self, state: Any) -> None:
        """Read from the API's state from now on, and count the approvals if the count is old.

        Args:
            state: The application's `state`: its engines, gateway and sessions.
        """
        self.state = state
        sessions = getattr(state, "sessions", None)
        if sessions is None or not self.approvals.stale(self._ticker(), APPROVALS_FRESH_SECONDS):
            return
        rows = await self._count("approvals", sessions, APPROVALS_SQL)
        if rows is not None:
            self.approvals = Cached(int(rows[0][0]), self._ticker())

    async def refresh_worker(self, sessions: Any) -> None:
        """Count the jobs and the outbox, each if its count is old.

        Args:
            sessions: The worker's session factory.
        """
        now = self._ticker()
        if self.jobs.stale(now, WORKER_COUNTS_FRESH_SECONDS):
            rows = await self._count("jobs", sessions, JOBS_SQL)
            if rows is not None:
                found = {(str(queue), str(status)): int(count) for queue, status, count in rows}
                self.jobs = Cached(found, self._ticker())
        if self.outbox.stale(now, WORKER_COUNTS_FRESH_SECONDS):
            rows = await self._count("outbox", sessions, OUTBOX_SQL)
            if rows is not None:
                self.outbox = Cached(int(rows[0][0]), self._ticker())

    async def _count(self, source: str, sessions: Any, sql: str) -> list[tuple[Any, ...]] | None:
        """Run one count as the system; `None` (logged once until it works again) on failure."""
        try:
            async with (
                asyncio.timeout(COUNT_TIMEOUT_SECONDS),
                transaction(sessions, system_context(SYSTEM_REASON)) as session,
            ):
                connection = await session.connection()
                result = await connection.exec_driver_sql(sql)
                rows = [tuple(row) for row in result]
        except Exception as error:  # noqa: BLE001 - a scrape answers with the last count
            if source not in self._failing:
                self._failing.add(source)
                log.warning("metrics_count_failed", source=source, error=type(error).__name__)
            return None
        self._failing.discard(source)
        return rows

    # The gauges' callbacks: each returns what it can read, and nothing when it cannot.

    def pool_connections(self, _options: CallbackOptions) -> Iterable[Observation]:
        """The main and AI pools' connections, by state."""
        found = []
        for pool_name, attribute in POOLS:
            states = pool_states(getattr(self.state, attribute, None))
            for state, count in states.items():
                found.append(Observation(count, {"pool": pool_name, "state": state}))
        return found

    def requests_left_today(self, _options: CallbackOptions) -> Iterable[Observation]:
        """What each model has left today, where its quota knows."""
        return [
            Observation(left, {"model": model.model})
            for model in self._models()
            if isinstance(left := getattr(model, "requests_left_today", None), int)
        ]

    def breakers_open(self, _options: CallbackOptions) -> Iterable[Observation]:
        """Whether each model's breaker is open: 1, or 0."""
        return [
            Observation(int(model.breaker == BREAKER_OPEN), {"model": model.model})
            for model in self._models()
        ]

    def approvals_pending(self, _options: CallbackOptions) -> Iterable[Observation]:
        """The approvals waiting, as last counted."""
        value = self.approvals.value
        return [] if value is None else [Observation(value)]

    def jobs_by_state(self, _options: CallbackOptions) -> Iterable[Observation]:
        """The jobs waiting and running by queue, as last counted."""
        counts = self.jobs.value or {}
        return [
            Observation(count, {"queue": queue, "status": status})
            for (queue, status), count in sorted(counts.items())
        ]

    def outbox_pending(self, _options: CallbackOptions) -> Iterable[Observation]:
        """The domain events not yet relayed, as last counted."""
        value = self.outbox.value
        return [] if value is None else [Observation(value)]

    def _models(self) -> list[Any]:
        gateway = getattr(self.state, "gateway", None)
        if gateway is None:
            return []
        try:
            return list(gateway.status().models)
        except Exception as error:  # noqa: BLE001 - a scrape never fails on one source
            log.warning("metrics_gateway_status_failed", error=type(error).__name__)
            return []


def pool_states(engine: Any) -> dict[str, int]:
    """Return a pooled engine's connections by state; empty for no engine or no pool to count.

    Args:
        engine: An async engine (its `pool` is the queue pool), or `None`.

    Returns:
        `checked_out`, `idle` and `overflow` (connections beyond the pool's size).
    """
    pool: Any = getattr(engine, "pool", None)
    if not callable(getattr(pool, "checkedout", None)):
        return {}
    return {
        "checked_out": int(pool.checkedout()),
        "idle": int(pool.checkedin()),
        # The pool counts its overflow from minus its size; only what is past zero is open.
        "overflow": max(int(pool.overflow()), 0),
    }
