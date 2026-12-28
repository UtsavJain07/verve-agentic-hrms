"""A worker killed mid-queue: the jobs it held are retried, and every effect happens once.

Fifteen leave requests are made through the API, each recording an event whose relay queues a
notification job and an e-mail job: thirty jobs. A `verve worker` process runs them one at a
time, slowed by `INFRA_FAULTS=db:latency=200` so it can be stopped part way: once ten jobs have
succeeded it is killed with SIGKILL while it holds one. `retry_stalled(app,
seconds_since_heartbeat=2)` puts that job back in the queue, and a second worker process runs
the rest. Every job ends done, every event has its notifications and e-mails, and none is
doubled: one notification per event and person, one e-mail per event and address.
"""

import asyncio
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Final, LiteralString

import httpx

from testkit.databases import Database, fetch_all
from testkit.jobs import Jobs, ask_for_leave
from verve.jobs.app import retry_stalled
from verve.modules.identity.schemas import Persona

EVENTS: Final = 15
JOBS: Final = 2 * EVENTS
KILL_AFTER: Final = 10
STALLED_SECONDS: Final = 2
START_SECONDS: Final = 30.0
FINISH_SECONDS: Final = 30.0
DAYS: Final = (date(2026, 11, 2), date(2026, 11, 3), date(2026, 11, 4))
ASKERS: Final = (Persona.PRIYA, Persona.ROHAN, Persona.ARJUN, Persona.KABIR, Persona.MEERA)
JOB_STATUSES: Final = (
    "SELECT task_name, status::text, count(*) FROM procrastinate.procrastinate_jobs "
    "GROUP BY task_name, status ORDER BY task_name, status"
)
SUCCEEDED: Final = (
    "SELECT count(*) FILTER (WHERE status = 'succeeded'), "
    "count(*) FILTER (WHERE status = 'doing') FROM procrastinate.procrastinate_jobs"
)
WORKERS: Final = "SELECT count(*) FROM procrastinate.procrastinate_workers"
NOTIFICATIONS: Final = (
    "SELECT event_id::text, count(*), count(DISTINCT user_id) FROM app.notifications "
    "WHERE event_id IS NOT NULL GROUP BY event_id"
)
EMAILS: Final = (
    "SELECT event_id::text, count(*), count(DISTINCT to_address) FROM app.email_outbox "
    "WHERE event_id IS NOT NULL GROUP BY event_id"
)


def counted(company: Database, query: LiteralString) -> tuple[int, ...]:
    """Return the one row of a counting query."""
    ((*values,),) = fetch_all(company.owner_url, query)
    return tuple(int(value) for value in values)


async def until(condition: Callable[[], bool], seconds: float, what: str) -> None:
    """Wait until `condition` holds, polling the database every 50 ms."""
    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError(f"Timed out waiting for {what}.")
        await asyncio.sleep(0.05)


@contextmanager
def worker_process(
    company: Database, anchor: date, folder: Path, name: str, **extra: str
) -> Iterator[subprocess.Popen[bytes]]:
    """Run `verve worker` on the company copy, one job at a time, from an empty folder.

    The environment holds only what the worker needs: no env file is found, nothing of this
    process's environment is passed on but the path, and the fake model is the only one.
    """
    environment = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(folder),
        "APP_PROFILE": "test",
        "APP_ANCHOR_DATE": anchor.isoformat(),
        "DATABASE_URL": company.app_url,
        "LLM_MODE": "fake",
        "WORKER_CONCURRENCY": "1",
        **extra,
    }
    verve = Path(sys.executable).with_name("verve")
    with (folder / f"{name}.log").open("wb") as log:
        process = subprocess.Popen(  # noqa: S603 - the project's own command, fixed arguments
            [str(verve), "worker"], cwd=folder, env=environment, stdout=log, stderr=log
        )
        try:
            yield process
        finally:
            if process.poll() is None:
                process.send_signal(signal.SIGTERM)
                try:
                    process.wait(timeout=FINISH_SECONDS)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


async def test_a_killed_worker_leaves_every_job_done_once(
    api: httpx.AsyncClient,
    as_: Callable[[Persona], dict[str, str]],
    company: Database,
    jobs: Jobs,
    anchor: date,
    tmp_path: Path,
) -> None:
    events = [
        await ask_for_leave(api, company, as_(persona), day) for persona in ASKERS for day in DAYS
    ]
    started = time.perf_counter()

    with worker_process(company, anchor, tmp_path, "first", INFRA_FAULTS="db:latency=200") as first:
        await until(
            lambda: counted(company, SUCCEEDED)[0] >= KILL_AFTER and counted(company, SUCCEEDED)[1],
            START_SECONDS,
            "ten jobs done and one held",
        )
        first.send_signal(signal.SIGKILL)
        first.wait(timeout=FINISH_SECONDS)
    done_at_kill, held_at_kill = counted(company, SUCCEEDED)
    # The killed worker sends no more heartbeats; past the threshold its job counts as stalled.
    await asyncio.sleep(STALLED_SECONDS + 0.5)
    retried = await retry_stalled(jobs.queue, seconds_since_heartbeat=STALLED_SECONDS)

    with worker_process(company, anchor, tmp_path, "second"):
        await until(
            lambda: counted(company, SUCCEEDED)[0] == JOBS, FINISH_SECONDS, "every job done"
        )
    took = time.perf_counter() - started

    assert first.returncode == -signal.SIGKILL
    assert KILL_AFTER <= done_at_kill < JOBS
    assert held_at_kill == 1
    assert retried == 1
    assert fetch_all(company.owner_url, JOB_STATUSES) == [
        ("verve.email", "succeeded", EVENTS),
        ("verve.notify", "succeeded", EVENTS),
    ]
    notified = {
        event: (rows, people) for event, rows, people in fetch_all(company.owner_url, NOTIFICATIONS)
    }
    mailed = {
        event: (rows, addresses) for event, rows, addresses in fetch_all(company.owner_url, EMAILS)
    }
    assert sorted(notified) == sorted(mailed) == sorted(events)
    # Once each: one notification per event and person, one e-mail per event and address.
    assert all(rows == people >= 1 for rows, people in notified.values()), notified
    assert all(rows == addresses >= 1 for rows, addresses in mailed.values()), mailed
    assert took < START_SECONDS + FINISH_SECONDS
