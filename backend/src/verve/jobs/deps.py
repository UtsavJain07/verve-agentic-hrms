"""What jobs need from the process that runs them: sessions, the broker and the clock."""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from procrastinate import JobContext
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verve.core.broker import Broker
from verve.core.clock import Clock

DEPS_KEY: Final = "deps"


@dataclass(frozen=True, slots=True)
class JobDeps:
    """The worker's shared objects, handed to every job through its context.

    Attributes:
        sessions: The session factory; jobs open their own transactions as the system.
        broker: Where consumers publish realtime events after they commit.
        clock: The application clock.
    """

    sessions: async_sessionmaker[AsyncSession]
    broker: Broker
    clock: Clock


def deps_of(context: JobContext) -> JobDeps:
    """Return the dependencies the worker put in a job's context."""
    deps = context.additional_context[DEPS_KEY]
    if not isinstance(deps, JobDeps):  # pragma: no cover - the worker always sets them
        raise TypeError("The worker did not provide the job dependencies.")
    return deps


def scheduled_time(timestamp: int) -> datetime:
    """Return the time a periodic job was scheduled for, from procrastinate's Unix timestamp.

    Periodic jobs derive their period from this time rather than from when they happen to run,
    so a late or repeated run works on the same period.
    """
    return datetime.fromtimestamp(timestamp, tz=UTC)
