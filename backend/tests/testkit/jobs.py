"""The worker's side of a test company: job dependencies, the queue and helpers to wait on it."""

import asyncio
import random
import time
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date
from typing import Any, Final

import httpx
import procrastinate

from testkit.ai import fake_gateway
from testkit.databases import Database, fetch_all
from testkit.leave import application, apply
from verve.core.broker import BrokerEvent, MemoryBroker
from verve.core.clock import FrozenClock
from verve.core.db import make_engine, make_session_factory
from verve.core.ids import IdFactory
from verve.core.payroll_rules import load_payroll_rules
from verve.jobs.app import make_job_app
from verve.jobs.deps import DEPS_KEY, JobDeps
from verve.jobs.relay import Relay

# The frozen clock's day in every test of the seeded company.
ANCHOR: Final = date(2026, 10, 26)


class RecordingBroker(MemoryBroker):
    """A broker that also remembers everything published, for the tests to check."""

    def __init__(self) -> None:
        super().__init__()
        self.published: list[tuple[uuid.UUID, BrokerEvent]] = []

    async def publish(self, user_id: uuid.UUID, event: BrokerEvent) -> None:
        """Remember the event, then hand it to this process's subscribers."""
        self.published.append((user_id, event))
        await super().publish(user_id, event)


@dataclass
class Jobs:
    """The worker's side of the company: its dependencies and its job queue.

    Attributes:
        deps: What jobs receive from the worker: sessions as `verve_app`, the broker, the clock,
            the payroll rules the backend ships with and a gateway on the fake provider.
        queue: The job queue, open, without schedules: it runs only what a test queues.
        broker: The broker in `deps`, which remembers what was published.
    """

    deps: JobDeps
    queue: procrastinate.App
    broker: RecordingBroker

    def relay(self, **options: Any) -> Relay:
        """Return an outbox relay over the company's queue."""
        return Relay(self.deps.sessions, self.queue, **options)

    async def work(self, *queues: str) -> None:
        """Run a worker until the queues are empty (the events queue by default)."""
        await self.queue.run_worker_async(
            queues=list(queues or ("events",)),
            name="test-worker",
            wait=False,
            listen_notify=False,
            install_signal_handlers=False,
            fetch_job_polling_interval=0.1,
            additional_context={DEPS_KEY: self.deps},
        )


@asynccontextmanager
async def company_jobs(app_url: str) -> AsyncIterator[Jobs]:
    """Open the worker's side of a company database, as `verve_app`."""
    clock = FrozenClock(ANCHOR)
    engine = make_engine(app_url)
    sessions = make_session_factory(
        engine,
        clock=clock,
        ids=IdFactory(clock, random.Random(7), "worker"),
    )
    broker = RecordingBroker()
    gateway = fake_gateway()
    # Without schedules: the worker runs only what each test queues, whatever the real time.
    queue = make_job_app(app_url, max_size=4, scheduled=False)
    deps = JobDeps(sessions, broker, clock, load_payroll_rules(None), gateway)
    try:
        async with queue.open_async():
            yield Jobs(deps, queue, broker)
    finally:
        await gateway.aclose()
        await engine.dispose()


async def ask_for_leave(
    api: httpx.AsyncClient, company: Database, headers: dict[str, str], start: date
) -> str:
    """Ask for a day of casual leave and return the id of the event it recorded."""
    ((casual,),) = fetch_all(company.owner_url, "SELECT id FROM app.leave_types WHERE code = 'CL'")
    response = await apply(api, headers, application(casual, start, start))
    assert response.status_code == 201, response.text
    ((event_id,),) = fetch_all(
        company.owner_url,
        "SELECT id FROM app.domain_events WHERE aggregate_id = %s",
        (response.json()["id"],),
    )
    return str(event_id)


def delivered(company: Database, event_id: str) -> tuple[int, int]:
    """Return how many notifications and emails an event produced."""
    ((notifications, emails),) = fetch_all(
        company.owner_url,
        "SELECT (SELECT count(*) FROM app.notifications WHERE event_id = %s), "
        "(SELECT count(*) FROM app.email_outbox WHERE event_id = %s)",
        (event_id, event_id),
    )
    return notifications, emails


async def until(condition: Callable[[], bool], seconds: float = 10.0) -> None:
    """Wait until `condition` holds, failing the test after `seconds`."""
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "timed out waiting"
        await asyncio.sleep(0.05)
