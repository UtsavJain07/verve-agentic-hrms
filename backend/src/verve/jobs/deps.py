"""What jobs need from the process that runs them: sessions, broker, clock, rules and gateway."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final

from procrastinate import JobContext
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verve.ai.llm import Gateway
from verve.core.broker import Broker
from verve.core.clock import Clock
from verve.core.config import DEFAULT_AGENT_THREAD_RETENTION_DAYS, DEFAULT_GUARD_FLAG_THRESHOLD
from verve.modules.payroll.rules import RulesBook

DEPS_KEY: Final = "deps"
DEFAULT_THREAD_RETENTION: Final = timedelta(days=DEFAULT_AGENT_THREAD_RETENTION_DAYS)


@dataclass(frozen=True, slots=True)
class JobDeps:
    """The worker's shared objects, handed to every job through its context.

    Attributes:
        sessions: The session factory; jobs open their own transactions as the system.
        broker: Where consumers publish realtime events after they commit.
        clock: The application clock.
        payroll_rules: The payroll rules the worker loaded at startup, by financial year.
        gateway: The AI gateway, which the knowledge jobs embed passages through.
        thread_retention: How long an untouched assistant conversation is kept before the
            nightly prune deletes it (`AGENT_THREAD_RETENTION_DAYS`).
        guard_flag_threshold: The guard score at or above which the screening job flags a
            resume (`GUARD_FLAG_THRESHOLD`).
    """

    sessions: async_sessionmaker[AsyncSession]
    broker: Broker
    clock: Clock
    payroll_rules: RulesBook
    gateway: Gateway
    thread_retention: timedelta = DEFAULT_THREAD_RETENTION
    guard_flag_threshold: float = DEFAULT_GUARD_FLAG_THRESHOLD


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
