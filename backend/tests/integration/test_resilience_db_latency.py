"""A slow database: every main-pool transaction waits 200 ms first (`INFRA_FAULTS=db:latency=200`).

The API runs on a real socket with the fault in its settings. Reads from concurrent clients all
succeed, each at least 200 ms later and well within the pool's 10 s timeout, and an assistant
turn on the fake model completes: slower, never failing.
"""

from datetime import date
from typing import Final

import httpx

from testkit import LogCapture, SettingsMaker, bearer
from testkit.chaos import crud_requests, run_load, serving_in_thread, start_turn, wait_for_run
from testkit.databases import Database
from testkit.rls import persona_principals
from verve.core.config import AppProfile, LlmMode
from verve.main import create_app
from verve.modules.identity.schemas import Persona

LATENCY_SECONDS: Final = 0.2
POOL_TIMEOUT_SECONDS: Final = 10.0
REQUESTS: Final = 60
CLIENTS: Final = 10
TURN_SECONDS: Final = 15.0


async def test_with_a_slow_database_reads_and_a_turn_still_succeed(
    make_settings: SettingsMaker, company: Database, logs: LogCapture, anchor: date
) -> None:
    settings = make_settings(
        app_profile=AppProfile.TEST,
        app_anchor_date=anchor,
        database_url=company.app_url,
        llm_mode=LlmMode.FAKE,
        infra_faults="db:latency=200",
    )
    app = create_app(settings)
    logs.start()
    people = persona_principals(company.owner_url)
    signed_in = [
        (bearer(app, people[persona]), people[persona].employee_id)
        for persona in (Persona.PRIYA, Persona.ARJUN, Persona.MEERA)
    ]
    priya = bearer(app, people[Persona.PRIYA])

    with serving_in_thread(app) as served:
        report = await run_load(
            served.base_url, crud_requests(signed_in, REQUESTS), clients=CLIENTS
        )
        async with httpx.AsyncClient(base_url=served.base_url, timeout=30) as http:
            run_id = await start_turn(http, priya, "Hello")
            run = await wait_for_run(http, priya, run_id, within_seconds=TURN_SECONDS)

    assert settings.infra_faults.db_latency_ms == 200
    assert report.server_errors == []
    assert report.statuses() == {200: REQUESTS}
    times = [answer.seconds for answer in report.answers]
    # Every read opens a transaction, so each waits at least the injected 200 ms.
    assert min(times) >= LATENCY_SECONDS
    assert max(times) < POOL_TIMEOUT_SECONDS
    assert run["status"] == "completed"
    assert run["outcome"] == "answered"
