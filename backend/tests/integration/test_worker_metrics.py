"""The worker's metrics endpoint: job runs, jobs waiting by queue, the outbox, and the token.

The endpoint runs as `verve worker` starts it, on 127.0.0.1 and a free port here, over a copy of
the demo company; jobs run through the test kit's worker in the same process. Tokens are made
when the test runs.
"""

import secrets
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import date
from http.server import ThreadingHTTPServer
from typing import Final, LiteralString

import httpx
import pytest
from pydantic import SecretStr

from testkit.databases import Database, fetch_all
from testkit.jobs import Jobs, ask_for_leave
from verve.core.config import AppProfile, WorkerSettings
from verve.metrics import Metrics, configure_metrics
from verve.metrics import worker as metrics_worker
from verve.modules.identity.schemas import Persona

NEXT_MONDAY: Final = date(2026, 11, 2)
OUTBOX: Final = "SELECT count(*) FROM app.domain_events WHERE published_at IS NULL"
WAITING: Final = (
    "SELECT count(*) FROM procrastinate.procrastinate_jobs "
    "WHERE queue_name = 'events' AND status = 'todo'"
)


def counted(company: Database, query: LiteralString) -> int:
    ((count,),) = fetch_all(company.owner_url, query)
    return int(count)


def settings_for(company: Database, anchor: date, token: str | None = None) -> WorkerSettings:
    return WorkerSettings(
        _env_file=None,
        app_profile=AppProfile.TEST,
        app_anchor_date=anchor,
        database_url=SecretStr(company.app_url),
        metrics_enabled=True,
        metrics_token=SecretStr(token) if token else None,
    )


@asynccontextmanager
async def endpoint(
    settings: WorkerSettings,
) -> AsyncIterator[tuple[Metrics, ThreadingHTTPServer, httpx.AsyncClient]]:
    measured = configure_metrics(settings, "verve-worker")
    assert measured is not None
    server = metrics_worker.start(settings, host="127.0.0.1", port=0)
    assert server is not None
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        async with httpx.AsyncClient(base_url=base, timeout=10) as scraper:
            yield measured, server, scraper
    finally:
        measured.shutdown()


def sample(text: str, line_start: str) -> float | None:
    for line in text.splitlines():
        if line.startswith(line_start + " "):
            return float(line.rsplit(" ", 1)[1])
    return None


async def test_the_worker_serves_job_runs_jobs_by_queue_and_the_outbox(
    company: Database,
    jobs: Jobs,
    api: httpx.AsyncClient,
    as_: Callable[[Persona], dict[str, str]],
    anchor: date,
) -> None:
    async with endpoint(settings_for(company, anchor)) as (_, _, scraper):
        await ask_for_leave(api, company, as_(Persona.PRIYA), NEXT_MONDAY)
        outbox_before = counted(company, OUTBOX)
        waiting = await scraper.get("/metrics")
        await jobs.relay().drain()
        await jobs.work()
        ran = await scraper.get("/metrics")

    assert waiting.status_code == 200
    assert waiting.headers["content-type"] == "text/plain; version=0.0.4; charset=utf-8"
    # Before the relay: the new event waits in the outbox, and no job has run.
    assert sample(waiting.text, "verve_outbox_pending") == outbox_before
    assert outbox_before >= 1
    assert "verve_job_runs_total" not in waiting.text
    # After: each consumer ran once and succeeded, timed in the histogram.
    for task in ("verve.notify", "verve.email"):
        runs = sample(ran.text, f'verve_job_runs_total{{task="{task}",outcome="succeeded"}}')
        count = sample(
            ran.text, f'verve_job_duration_seconds_count{{task="{task}",outcome="succeeded"}}'
        )
        assert (runs, count) == (1, 1), task
    assert "verve_http_in_flight" not in ran.text


async def test_the_jobs_gauge_counts_waiting_jobs_by_queue(
    company: Database,
    jobs: Jobs,
    api: httpx.AsyncClient,
    as_: Callable[[Persona], dict[str, str]],
    anchor: date,
) -> None:
    await ask_for_leave(api, company, as_(Persona.PRIYA), NEXT_MONDAY)
    await jobs.relay().drain()
    waiting, outbox = counted(company, WAITING), counted(company, OUTBOX)
    async with endpoint(settings_for(company, anchor)) as (_, _, scraper):
        scraped = await scraper.get("/metrics")

    assert waiting >= 2
    assert sample(scraped.text, 'verve_jobs{queue="events",status="todo"}') == waiting
    assert sample(scraped.text, "verve_outbox_pending") == outbox


async def test_with_a_token_a_scrape_must_present_it_and_other_paths_are_404(
    company: Database, anchor: date
) -> None:
    token = secrets.token_urlsafe(32)
    async with endpoint(settings_for(company, anchor, token)) as (_, _, scraper):
        missing = await scraper.get("/metrics")
        wrong = await scraper.get("/metrics", headers={"Authorization": f"Bearer {token}x"})
        right = await scraper.get("/metrics", headers={"Authorization": f"Bearer {token}"})
        elsewhere = await scraper.get("/", headers={"Authorization": f"Bearer {token}"})

    assert (missing.status_code, wrong.status_code) == (401, 401)
    assert missing.headers["www-authenticate"] == "Bearer"
    assert token not in missing.text
    assert right.status_code == 200
    assert elsewhere.status_code == 404


async def test_the_endpoint_stops_with_the_metrics(company: Database, anchor: date) -> None:
    async with endpoint(settings_for(company, anchor)) as (measured, server, scraper):
        assert (await scraper.get("/metrics")).status_code == 200
        port = server.server_address[1]
        measured.shutdown()

    with pytest.raises(httpx.ConnectError):
        async with httpx.AsyncClient(timeout=2) as late:
            await late.get(f"http://127.0.0.1:{port}/metrics")


def test_without_live_metrics_nothing_is_started(company: Database, anchor: date) -> None:
    settings = settings_for(company, anchor)

    assert metrics_worker.start(settings, host="127.0.0.1", port=0) is None
