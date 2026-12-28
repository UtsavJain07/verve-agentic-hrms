"""The AI bulkhead and pool: model-backed requests cannot starve the rest of the API.

On the demo company in `fake` mode:

- with every place of the bulkhead taken (eight, as eight model-backed requests in flight would
  take them), the ninth model-backed request waits two seconds, then gets 503 `ai-busy` with
  `Retry-After`;
- the assistant's runs, policy answers and Ask your data check their connections out of the AI
  pool (seen on `pool.checkedout()` as each checkout happens);
- with every connection of the AI pool held, fifty reads succeed within their usual p95 plus
  50 ms, because they draw on the main pool.
"""

import asyncio
import contextlib
import time
from collections.abc import Iterator
from datetime import date
from typing import Any, Final

import httpx
from fastapi import FastAPI
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine

from testkit import AppRunner, SettingsMaker, bearer
from testkit.chaos import (
    Answer,
    LoadReport,
    Request,
    crud_requests,
    percentile,
    start_turn,
    wait_for_run,
)
from testkit.databases import Database
from testkit.rls import persona_principals
from verve.core.bulkhead import AiBulkhead, AiKind
from verve.core.config import AppProfile, LlmMode
from verve.main import create_app
from verve.modules.identity.schemas import Persona

READS: Final = 50
CLIENTS: Final = 10
QUEUE_WAIT_SECONDS: Final = 2.0
# The bulkhead's wait, give or take a busy machine.
WAIT_SLACK_SECONDS: Final = 1.5
READ_SLACK_SECONDS: Final = 0.05
TURN_SECONDS: Final = 15.0
QUESTION: Final = "How many days of earned leave can I carry forward to the next year?"
ANALYTICS_QUESTION: Final = "How many people joined each month this year?"


@contextlib.contextmanager
def checkouts(engine: AsyncEngine) -> Iterator[list[int]]:
    """Record `pool.checkedout()` at each checkout from the engine's pool while the block runs."""
    seen: list[int] = []
    pool = engine.sync_engine.pool

    def record(*_: Any) -> None:
        seen.append(pool.checkedout())

    event.listen(pool, "checkout", record)
    try:
        yield seen
    finally:
        event.remove(pool, "checkout", record)


async def reads(
    client: httpx.AsyncClient, requests: list[Request], *, clients: int = CLIENTS
) -> LoadReport:
    """Send the reads through the in-process client from `clients` concurrent senders."""
    queue: asyncio.Queue[Request] = asyncio.Queue()
    for request in requests:
        queue.put_nowait(request)
    answers: list[Answer] = []
    began = time.perf_counter()

    async def sender() -> None:
        while not queue.empty():
            request = queue.get_nowait()
            started = time.perf_counter()
            response = await client.get(request.path, headers=dict(request.headers))
            answers.append(
                Answer(
                    request.path,
                    response.status_code,
                    time.perf_counter() - started,
                    started - began,
                )
            )

    await asyncio.gather(*(sender() for _ in range(clients)))
    return LoadReport(tuple(answers))


async def ninth_request(
    client: httpx.AsyncClient, bulkhead: AiBulkhead, places: int, headers: dict[str, str]
) -> tuple[httpx.Response, float]:
    """Take every place of the bulkhead, then ask a policy question; return its answer and wait."""
    async with contextlib.AsyncExitStack() as taken:
        for _ in range(places):
            await taken.enter_async_context(bulkhead.slot(AiKind.COPILOT))
        started = time.perf_counter()
        response = await client.post(
            "/api/v1/knowledge/ask", json={"question": QUESTION}, headers=headers
        )
        return response, time.perf_counter() - started


async def test_the_bulkhead_and_the_ai_pool_keep_model_requests_apart(
    make_settings: SettingsMaker, run_app: AppRunner, company: Database, anchor: date
) -> None:
    settings = make_settings(
        app_profile=AppProfile.TEST,
        app_anchor_date=anchor,
        database_url=company.app_url,
        llm_mode=LlmMode.FAKE,
    )
    app: FastAPI = create_app(settings)
    people = persona_principals(company.owner_url)
    priya, meera = bearer(app, people[Persona.PRIYA]), bearer(app, people[Persona.MEERA])
    signed_in = [
        (bearer(app, people[persona]), people[persona].employee_id)
        for persona in (Persona.PRIYA, Persona.ARJUN, Persona.ROHAN)
    ]
    capacity = settings.ai_db_pool_size + settings.ai_db_max_overflow

    async with run_app(app) as client:
        ai_engine: AsyncEngine = app.state.ai_engine
        bulkhead: AiBulkhead = app.state.bulkhead
        await reads(client, crud_requests(signed_in, READS))  # warm up
        usual = await reads(client, crud_requests(signed_in, READS))

        busy, waited = await ninth_request(client, bulkhead, settings.ai_max_concurrent, priya)
        free_again = bulkhead.in_use

        # The assistant's runs draw on the AI pool.
        with checkouts(ai_engine) as by_runs:
            run_id = await start_turn(client, priya, "Hello")
            run = await wait_for_run(client, priya, run_id, within_seconds=TURN_SECONDS)
        # Nothing else draws on the AI pool from here on.
        await app.state.copilot.supervisor.stop()
        with checkouts(ai_engine) as by_answers:
            answered = await client.post(
                "/api/v1/knowledge/ask", json={"question": QUESTION}, headers=priya
            )
        with checkouts(ai_engine) as by_data:
            data = await client.post(
                "/api/v1/analytics/questions",
                json={"question": ANALYTICS_QUESTION},
                headers=meera,
            )

        # Every AI connection held: the reads use the main pool and keep their pace.
        held = [await ai_engine.connect() for _ in range(capacity)]
        try:
            full = ai_engine.sync_engine.pool.checkedout()
            starved = await reads(client, crud_requests(signed_in, READS))
        finally:
            for connection in held:
                await connection.close()

    assert busy.status_code == 503
    assert busy.headers["retry-after"] == "5"
    assert busy.json()["type"] == "urn:verve:problem:ai-busy"
    assert QUEUE_WAIT_SECONDS <= waited < QUEUE_WAIT_SECONDS + WAIT_SLACK_SECONDS
    assert free_again == 0
    assert run["status"] == "completed"
    assert app.state.copilot.deps.sessions is app.state.ai_sessions
    assert by_runs
    assert min(by_runs) >= 1
    assert answered.status_code == 200
    assert by_answers
    assert min(by_answers) >= 1
    assert data.status_code in {200, 422}, data.text
    assert by_data
    assert min(by_data) >= 1
    assert full == capacity
    assert usual.statuses() == {200: READS}
    assert starved.statuses() == {200: READS}
    assert starved.p95() <= usual.p95() + READ_SLACK_SECONDS, (usual.p95(), starved.p95())
    assert percentile([answer.seconds for answer in starved.answers], 100) < QUEUE_WAIT_SECONDS
