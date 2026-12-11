"""The job queue's set-up, the relay's listener and the worker's startup check.

The set-up covers task names, schedules and the times periodic jobs work on.
"""

import asyncio
import contextlib
import secrets
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final

import procrastinate
import psycopg
import pytest
from procrastinate import testing

from testkit import LogCapture
from verve.core.config import AppProfile, WorkerSettings
from verve.jobs import app as jobs_app
from verve.jobs import relay as relay_module
from verve.jobs.app import (
    CONSUMER_TASKS,
    EVENTS_QUEUE,
    RETRY_STALLED_TASK,
    SCHEDULE_QUEUE,
    SCHEDULES,
    make_job_app,
    periodic_task,
    register_tasks,
    retry_stalled,
    schedule_tasks,
)
from verve.jobs.deps import DEPS_KEY, JobDeps, scheduled_time
from verve.jobs.relay import Relay, _wait_any
from verve.jobs.schedules import local_date
from verve.jobs.worker import WorkerStartupError, run_worker

# 00:05 in Kolkata on 1 November is 18:35 UTC on 31 October.
JUST_AFTER_MIDNIGHT: Final = datetime(2026, 10, 31, 18, 35, tzinfo=UTC)


def test_periodic_jobs_work_on_the_company_date_of_their_scheduled_time() -> None:
    assert scheduled_time(int(JUST_AFTER_MIDNIGHT.timestamp())) == JUST_AFTER_MIDNIGHT
    assert local_date(JUST_AFTER_MIDNIGHT) == date(2026, 11, 1)
    assert local_date(JUST_AFTER_MIDNIGHT - timedelta(minutes=40)) == date(2026, 10, 31)


def test_every_schedule_is_a_valid_cron_with_a_unique_name() -> None:
    names = [schedule.name for schedule in SCHEDULES]

    assert len(set(names)) == len(names)
    assert all(name.startswith("verve.") for name in names)
    assert all(len(schedule.cron.split()) == 5 for schedule in SCHEDULES)


def in_memory_app() -> procrastinate.App:
    return procrastinate.App(connector=testing.InMemoryConnector())


def test_the_tasks_are_registered_on_their_queues_and_scheduled_on_request() -> None:
    plain, scheduled = in_memory_app(), in_memory_app()

    register_tasks(plain)
    register_tasks(scheduled)
    schedule_tasks(scheduled)

    for consumer_task in CONSUMER_TASKS.values():
        assert plain.tasks[consumer_task].queue == EVENTS_QUEUE
    for schedule in SCHEDULES:
        assert plain.tasks[schedule.name].queue == SCHEDULE_QUEUE
    assert plain.tasks[RETRY_STALLED_TASK].queue == SCHEDULE_QUEUE
    assert not plain.periodic_registry.periodic_tasks
    assert len(scheduled.periodic_registry.periodic_tasks) == len(SCHEDULES) + 1


def test_the_queue_connects_with_a_small_pool_that_starts_empty() -> None:
    app = make_job_app("postgresql://verve_app:secret@db:5432/verve", max_size=3)

    assert app.connector._pool_args["min_size"] == 0  # type: ignore[attr-defined]
    assert app.connector._pool_args["max_size"] == 3  # type: ignore[attr-defined]
    assert app.periodic_registry.periodic_tasks


async def test_a_periodic_task_hands_its_job_the_scheduled_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[Any] = []

    async def run(deps: Any, when: datetime) -> int:
        seen.append((deps, when))
        return 1

    deps = object()
    context: Any = type("Context", (), {})()
    context.additional_context = {DEPS_KEY: deps}
    context.job = type("Job", (), {"task_name": "verve.example"})()
    monkeypatch.setattr(
        jobs_app, "deps_of", lambda job_context: job_context.additional_context[DEPS_KEY]
    )

    await periodic_task(run)(context, int(JUST_AFTER_MIDNIGHT.timestamp()))

    assert seen == [(deps, JUST_AFTER_MIDNIGHT)]


async def test_stalled_jobs_are_put_back_in_the_queue() -> None:
    retried: list[Any] = []

    class Manager:
        async def get_stalled_jobs(self, seconds_since_heartbeat: float) -> list[str]:
            assert seconds_since_heartbeat == jobs_app.STALLED_AFTER_SECONDS
            return ["first", "second"]

        async def retry_job(self, job: str) -> None:
            retried.append(job)

    app: Any = type("App", (), {"job_manager": Manager()})()

    assert await retry_stalled(app) == 2
    assert retried == ["first", "second"]


async def test_the_relay_waits_for_a_wake_up_a_stop_or_the_sweep() -> None:
    wake, stop = asyncio.Event(), asyncio.Event()

    await _wait_any(wake, stop, 0.01)
    wake.set()
    await asyncio.wait_for(_wait_any(wake, stop, 60), timeout=1)
    wake.clear()
    stop.set()
    await asyncio.wait_for(_wait_any(wake, stop, 60), timeout=1)


async def test_a_failed_relay_pass_is_logged_and_the_relay_carries_on(
    monkeypatch: pytest.MonkeyPatch, logs: LogCapture
) -> None:
    relay = Relay(sessions=None, job_app=None, sweep_seconds=0.01)  # type: ignore[arg-type]
    stop = asyncio.Event()
    passes = 0

    async def drain() -> int:
        nonlocal passes
        passes += 1
        if passes == 1:
            raise OSError("database unreachable")
        stop.set()
        return 0

    monkeypatch.setattr(relay, "drain", drain)
    await asyncio.wait_for(relay.run(stop), timeout=5)

    assert passes == 2
    (failed,) = logs.events("relay_pass_failed")
    assert failed["level"] == "error"


async def test_a_relay_whose_listening_connection_fails_keeps_trying(
    monkeypatch: pytest.MonkeyPatch, logs: LogCapture
) -> None:
    relay = Relay(
        sessions=None,  # type: ignore[arg-type]
        job_app=None,  # type: ignore[arg-type]
        listen_url="postgresql://nobody@127.0.0.1:1/verve",
    )
    monkeypatch.setattr(relay_module, "RECONNECT_SECONDS", 0.01)
    attempts = 0
    retried = asyncio.Event()

    async def connect(*_: object, **__: object) -> None:
        nonlocal attempts
        attempts += 1
        if attempts == 2:
            retried.set()
        # Name resolution and sockets fail with OSError rather than a driver error.
        raise OSError("Network is unreachable")

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", connect)
    listener = asyncio.create_task(relay._listen())
    try:
        await asyncio.wait_for(retried.wait(), timeout=5)
    finally:
        listener.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await listener

    assert attempts >= 2
    lost = logs.events("relay_listen_lost")
    assert len(lost) >= 1
    assert {(event["level"], event["error"]) for event in lost} == {("warning", "OSError")}


async def test_the_worker_does_not_start_while_its_database_is_unreachable(
    logs: LogCapture,
) -> None:
    password = secrets.token_hex(8)
    # Nothing listens on port 1, so the connection is refused at once.
    settings = WorkerSettings(
        _env_file=None,
        database_url=f"postgresql://verve_app:{password}@127.0.0.1:1/verve",
        app_profile=AppProfile.TEST,
        app_anchor_date=date(2026, 10, 26),
    )

    with pytest.raises(WorkerStartupError, match="The database of DATABASE_URL cannot be reached"):
        await run_worker(settings)

    (unreachable,) = logs.events("worker_database_unreachable")
    assert (unreachable["level"], unreachable["setting"], unreachable["error"]) == (
        "error",
        "DATABASE_URL",
        "OperationalError",
    )
    assert password not in logs.text
    assert not logs.events("worker_started")


def test_job_dependencies_are_found_in_the_job_context() -> None:
    deps = JobDeps(sessions=None, broker=None, clock=None)  # type: ignore[arg-type]
    context: Any = type("Context", (), {"additional_context": {DEPS_KEY: deps}})()

    assert jobs_app.deps_of(context) is deps
