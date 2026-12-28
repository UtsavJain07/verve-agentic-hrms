"""Redis cut mid-load: the API keeps serving, falls back to memory, and is ready again after.

The API runs on a real socket and reaches Redis through `testkit.chaos.TcpProxy`. Twenty
clients read pages, knock on the MCP endpoint without a token (its limit counts in Redis) and
search the policies (each search embeds, and the model quotas count in Redis). Five seconds in,
the proxy is cut for ten seconds: no request fails, the limits and the quotas fall back to this
process's memory, and `/health/ready` reads `degraded` while Redis is away and `ready` again
within ten seconds of its return.
"""

import asyncio
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from datetime import date
from typing import Final

import psycopg
from fastapi import FastAPI
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff

from testkit import LogCapture, SettingsMaker, bearer
from testkit.chaos import (
    Request,
    TcpProxy,
    crud_requests,
    free_port,
    polling,
    run_load,
    serving_in_thread,
)
from testkit.databases import Database
from testkit.rls import persona_principals
from verve.ai.llm.gateway import Gateway
from verve.ai.llm.quota import FallbackQuotaStore, RedisQuotaStore
from verve.core.config import AppProfile
from verve.core.db import libpq_url
from verve.main import create_app
from verve.modules.identity.schemas import Persona

CLIENTS: Final = 20
BEFORE_CUT_SECONDS: Final = 5.0
CUT_SECONDS: Final = 10.0
LOAD_SECONDS: Final = 22.0
READY_WITHIN_SECONDS: Final = 10.0
CRUD: Final = 480
KNOCKS: Final = 150
SEARCHES: Final = 30
REDIS_TIMEOUT_SECONDS: Final = 1.0
PING: Final = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
QUESTION: Final = "How many days of earned leave can I carry forward?"


@contextmanager
def worker_heartbeat(company: Database) -> Iterator[None]:
    """Register a job worker with a fresh heartbeat, so readiness depends on Redis alone."""
    with psycopg.connect(libpq_url(company.owner_url), autocommit=True) as conn:
        row = conn.execute(
            "INSERT INTO procrastinate.procrastinate_workers (last_heartbeat) "
            "VALUES (now()) RETURNING id"
        ).fetchone()
        assert row is not None
        try:
            yield
        finally:
            conn.execute("DELETE FROM procrastinate.procrastinate_workers WHERE id = %s", row)


def closing_with_the_app(app: FastAPI, client: Redis) -> None:
    """Close `client` at the end of the app's lifespan, on the loop that used it."""
    lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def closing(application: FastAPI) -> AsyncIterator[None]:
        async with lifespan(application):
            try:
                yield
            finally:
                await client.aclose()

    app.router.lifespan_context = closing


async def ready_again(readiness: list[tuple[float, int, dict[str, object]]], after: float) -> None:
    """Wait until readiness reads `ready` after `after`, for at most ten seconds."""
    async with asyncio.timeout(READY_WITHIN_SECONDS):
        while True:
            if any(at > after and body.get("status") == "ready" for at, _, body in readiness):
                return
            await asyncio.sleep(0.1)


def interleaved(*groups: list[Request]) -> list[Request]:
    """Mix the groups' requests evenly, so each kind is sent all through the load."""
    total = sum(len(group) for group in groups)
    placed = sorted(
        ((index + 0.5) / len(group), position, request)
        for position, group in enumerate(groups)
        for index, request in enumerate(group)
    )
    mixed = [request for _, _, request in placed]
    assert len(mixed) == total
    return mixed


async def test_a_redis_cut_under_load_falls_back_to_memory_and_recovers(
    make_settings: SettingsMaker,
    company: Database,
    redis_url: str,
    logs: LogCapture,
    anchor: date,
) -> None:
    port = free_port()
    with TcpProxy.for_url(redis_url) as proxy:
        through = proxy.url_through(redis_url)
        # The model quotas are kept in Redis through the proxy too, as a live stack keeps them.
        quotas = Redis.from_url(
            through,
            socket_connect_timeout=REDIS_TIMEOUT_SECONDS,
            socket_timeout=REDIS_TIMEOUT_SECONDS,
            retry=Retry(NoBackoff(), 0),
        )
        gateway = Gateway.fake(limits=True, quota_store=FallbackQuotaStore(RedisQuotaStore(quotas)))
        settings = make_settings(
            app_profile=AppProfile.TEST,
            app_anchor_date=anchor,
            database_url=company.app_url,
            redis_url=through,
            public_api_url=f"http://127.0.0.1:{port}",
        )
        app = create_app(settings, gateway=gateway)
        closing_with_the_app(app, quotas)
        logs.start()
        people = persona_principals(company.owner_url)
        signed_in = [
            (bearer(app, people[persona]), people[persona].employee_id)
            for persona in (Persona.PRIYA, Persona.ARJUN, Persona.ROHAN)
        ]
        meera = bearer(app, people[Persona.MEERA])
        requests = interleaved(
            crud_requests(signed_in, CRUD),
            [Request("POST", "/mcp", {}, PING)] * KNOCKS,
            [Request("GET", f"/api/v1/knowledge/search?q={QUESTION}", meera)] * SEARCHES,
        )

        with worker_heartbeat(company), serving_in_thread(app, port) as served:
            async with polling(served.base_url, "/health/ready") as readiness:
                began = time.monotonic()
                load = asyncio.create_task(
                    run_load(
                        served.base_url, requests, clients=CLIENTS, spread_seconds=LOAD_SECONDS
                    )
                )
                await asyncio.sleep(BEFORE_CUT_SECONDS)
                cut_at = time.monotonic() - began
                proxy.cut()
                await asyncio.sleep(CUT_SECONDS)
                restored_at = time.monotonic() - began
                proxy.restore()
                report = await load
                await ready_again(readiness, after=restored_at)
            states = [(at, status, body.get("status")) for at, status, body in readiness]
        await gateway.aclose()

    assert proxy.turned_away > 0
    assert report.server_errors == []
    statuses = report.statuses()
    assert set(statuses) <= {200, 401, 429}
    assert statuses[200] >= CRUD + SEARCHES
    # The load ran all through the cut, not around it.
    assert any(cut_at < answer.started < restored_at for answer in report.answers)
    assert report.answers[-1].started > restored_at
    # Ready before, degraded while Redis was away, ready again within ten seconds of its return.
    assert all(status == 200 for _, status, _ in states)
    assert any(at < cut_at and state == "ready" for at, _, state in states)
    during = [state for at, _, state in states if cut_at + 1 < at < restored_at]
    assert during
    assert set(during) == {"degraded"}
    back = [at for at, _, state in states if at > restored_at and state == "ready"]
    assert back
    assert back[0] - restored_at <= READY_WITHIN_SECONDS
    # Both kinds of counters fell back to memory rather than fail a request.
    assert logs.events("redis_counter_fallback")
    assert logs.events("quota_store_unavailable")
