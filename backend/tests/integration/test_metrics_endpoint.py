"""The API's `/metrics`: off by default, every instrument after real work, bounded series, a token.

With metrics off the route answers 404 and no module under `verve.metrics.` is loaded. With them
on, after requests, an event stream, model calls, a guardrail event, a run, a job and an export,
the text holds every instrument the API serves; route labels are templates and unknown paths are
`other`. Tokens are made when the test runs.
"""

import re
import secrets
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date
from typing import Any, Final

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr, ValidationError

from testkit import bearer
from testkit.ai import ManualTicker, prompt, prompts_with
from testkit.copilot_runs import TODAY, Harness, ask, copilot_on
from testkit.databases import Database
from testkit.jobs import Jobs, ask_for_leave
from testkit.mcp import create_token, post
from testkit.otlp import FakeOtlp
from testkit.rls import persona_principals
from verve.ai.copilot import runs
from verve.ai.llm import BudgetClass, Gateway, LLMRequest, PromptRef, Purpose, Tier
from verve.ai.llm.faults import Fault, FaultKind
from verve.ai.tracing import configure_tracing
from verve.core.config import AppProfile, Settings, TracingSettings
from verve.main import create_app
from verve.metrics import INSTRUMENT_NAMES, JOBS, OUTBOX_PENDING
from verve.modules.identity.schemas import Persona

METRICS: Final = "/metrics"
PRIMARY: Final = "openai/gpt-oss-120b"
NEXT_MONDAY: Final = date(2026, 11, 2)
PROMPTS: Final = prompts_with(prompt("test.ask", tier="strong", variables=("question",)))
# The worker observes these two; the API never does.
WORKER_ONLY: Final = frozenset({JOBS, OUTBOX_PENDING})
SAMPLE: Final = re.compile(r"([a-z_]+)(?:\{(.*)\})? (\S+)")
SERIES_LIMIT: Final = 2000
VARIED_REQUESTS: Final = 500


def families(text: str) -> dict[str, list[tuple[str, str, float]]]:
    """The exposition's samples by instrument name (`_total`, `_bucket`, `_sum`, `_count` off)."""
    found: dict[str, list[tuple[str, str, float]]] = {}
    types: dict[str, str] = {}
    for line in text.splitlines():
        if line.startswith("# TYPE "):
            _, _, name, kind = line.split(" ")
            types[name] = kind
            continue
        if line.startswith("#"):
            continue
        sample = SAMPLE.fullmatch(line)
        assert sample, line
        name = sample.group(1)
        family = next(f for f in types if name == f or name.startswith(f + "_"))
        base = family.removesuffix("_total")
        found.setdefault(base, []).append((name, sample.group(2) or "", float(sample.group(3))))
    return found


def labels_of(found: dict[str, list[tuple[str, str, float]]], name: str) -> list[str]:
    return [labels for _, labels, _ in found.get(name, [])]


def ask_strong() -> LLMRequest:
    return LLMRequest(
        purpose=Purpose.REWRITE,
        prompt=PromptRef(id="test.ask", version=1, variables={"question": "Sick leave?"}),
        tier=Tier.STRONG,
        budget_class=BudgetClass.INTERACTIVE,
    )


@asynccontextmanager
async def metrics_api(
    company: Database | None,
    test: Harness | None = None,
    *,
    token: str | None = None,
    gateway: Gateway | None = None,
    anchor: date = TODAY,
) -> AsyncIterator[tuple[FastAPI, httpx.AsyncClient]]:
    """The API with metrics on (and the test's copilot, if any), and a client for it."""
    values: dict[str, Any] = {"metrics_enabled": True}
    if token is not None:
        values["metrics_token"] = SecretStr(token)
    if company is not None:
        values["database_url"] = SecretStr(company.app_url)
    settings = Settings(
        _env_file=None, app_profile=AppProfile.TEST, app_anchor_date=anchor, **values
    )
    app = create_app(
        settings,
        lease_clock=test.lease_clock if test else None,
        copilot=test.copilot if test else None,
        gateway=gateway,
    )
    transport = httpx.ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://testserver") as client,
    ):
        yield app, client


def test_off_metrics_is_404_and_only_the_package_is_loaded(anchor: date) -> None:
    program = (
        "import asyncio, sys, httpx\n"
        "from verve.core.config import AppProfile, Settings\n"
        "from verve.main import create_app\n"
        "app = create_app(Settings(_env_file=None, app_profile=AppProfile.TEST, "
        f"app_anchor_date='{anchor.isoformat()}'))\n"
        "async def main():\n"
        "    transport = httpx.ASGITransport(app=app)\n"
        "    async with app.router.lifespan_context(app), httpx.AsyncClient(\n"
        "        transport=transport, base_url='http://testserver') as client:\n"
        "        print('found', (await client.get('/metrics')).status_code)\n"
        "        print('found', (await client.get('/api/v1/people')).status_code)\n"
        "asyncio.run(main())\n"
        "print('found', 'verve.metrics' in sys.modules)\n"
        "print('found', sorted(m for m in sys.modules if m.startswith('verve.metrics.')))\n"
    )

    found = subprocess.run(  # noqa: S603 - this interpreter, a fixed program
        [sys.executable, "-c", program],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )

    assert found.returncode == 0, found.stderr[-2000:]
    # The app logs to standard output too: only the program's own lines are read.
    printed = [line.split(" ", 1)[1] for line in found.stdout.splitlines() if line[:6] == "found "]
    assert printed == ["404", "401", "True", "[]"]


async def test_on_every_instrument_is_served_after_real_work(company: Database, jobs: Jobs) -> None:
    people = persona_principals(company.owner_url)
    priya, meera = people[Persona.PRIYA], people[Persona.MEERA]
    # One failover: the primary is rate limited for longer than a retry waits.
    gateway = Gateway.fake(
        prompts=PROMPTS,
        ticker=ManualTicker(),
        limits=True,
        faults=[Fault(FaultKind.RATE_LIMITED, target=PRIMARY, count=1, retry_after=30)],
    )
    with FakeOtlp() as receiver:
        export = TracingSettings(
            _env_file=None,
            app_profile=AppProfile.TEST,
            langfuse_public_key="pk-lf-" + secrets.token_hex(8),
            langfuse_secret_key="sk-lf-" + secrets.token_hex(16),
            langfuse_base_url=receiver.base_url,
            langfuse_project_id="verve-test",
            langfuse_max_spans_per_day=2,
        )
        tracing = configure_tracing(export, "verve-api")
        assert tracing is not None
        assert tracing.provider is not None
        try:
            async with (
                copilot_on(company) as test,
                metrics_api(company, test, gateway=gateway) as (app, api),
            ):
                # Requests: a route with a parameter, an unknown path, a health check.
                employee = await api.get(
                    f"/api/v1/people/{meera.employee_id}", headers=bearer(app, meera)
                )
                missing = await api.get("/no/such/path")
                await api.get("/health/live")
                # A run and its event stream, which ends with the run's last event.
                run_id = await ask(test.sessions, priya)
                await runs.execute_turn(test.deps, run_id)
                stream = await api.get(
                    f"/api/v1/copilot/runs/{run_id}/events", headers=bearer(app, priya)
                )
                # A model call that fails over.
                await app.state.gateway.complete(ask_strong())
                # A guardrail event: a read-only token asks for a write tool.
                token, _ = await create_token(api, bearer(app, priya))
                denied = await post(
                    api, token, "tools/call", {"name": "request_leave", "arguments": {}}
                )
                # A job.
                await ask_for_leave(api, company, bearer(app, priya), NEXT_MONDAY)
                await jobs.relay().drain()
                await jobs.work()
                # The export: two spans fit today's cap, the rest are dropped.
                assert tracing.provider.force_flush()
                scraped = await api.get(METRICS)
        finally:
            tracing.shutdown()

    assert (employee.status_code, missing.status_code, stream.status_code) == (200, 404, 200)
    assert denied.status_code == 400
    assert scraped.status_code == 200
    assert scraped.headers["content-type"] == "text/plain; version=0.0.4; charset=utf-8"
    found = families(scraped.text)
    assert set(INSTRUMENT_NAMES) - WORKER_ONLY - set(found) == set()
    requests = labels_of(found, "verve_http_requests")
    assert 'method="GET",route="/api/v1/people/{employee_id}",status_class="2xx"' in requests
    assert 'method="GET",route="other",status_class="4xx"' in requests
    assert not [labels for labels in requests if "/metrics" in labels or "/health" in labels]
    assert not [labels for labels in requests if str(meera.employee_id) in labels]
    assert 'route="/api/v1/copilot/runs/{run_id}/events"' in labels_of(
        found, "verve_sse_connections"
    )
    assert f'from_model="{PRIMARY}"' in labels_of(found, "verve_llm_failovers")
    assert 'check="tool_scope",action="block"' in labels_of(found, "verve_guardrail_events")
    assert any(
        'reason="daily_cap"' in labels
        for labels in labels_of(found, "verve_langfuse_spans_dropped")
    )
    pools = labels_of(found, "verve_db_pool_connections")
    assert 'pool="main",state="checked_out"' in pools
    assert 'pool="ai",state="idle"' in pools
    # The stream is counted as a request but not timed.
    durations = labels_of(found, "verve_http_request_duration_seconds")
    assert not [labels for labels in durations if "/events" in labels]


async def test_series_stay_bounded_after_many_varied_requests(company: Database) -> None:
    meera = persona_principals(company.owner_url)[Persona.MEERA]
    async with metrics_api(company) as (app, api):
        headers = bearer(app, meera)
        for index in range(VARIED_REQUESTS):
            match index % 4:
                case 0:
                    await api.get(f"/api/v1/people/{uuid.uuid4()}", headers=headers)
                case 1:
                    await api.get(f"/api/v1/people?q=n{index}", headers=headers)
                case 2:
                    await api.get(f"/random/{secrets.token_hex(4)}/{index}")
                case _:
                    await api.post(f"/api/v1/nothing-{index}", json={"i": index})
        scraped = await api.get(METRICS)

    series = [line for line in scraped.text.splitlines() if line and not line.startswith("#")]
    assert len(series) < SERIES_LIMIT
    routes = {
        match.group(1)
        for line in series
        if (match := re.search(r'route="([^"]*)"', line)) is not None
    }
    assert routes <= {"/api/v1/people/{employee_id}", "/api/v1/people", "other"}


async def test_with_a_token_a_scrape_must_present_it(anchor: date) -> None:
    token = secrets.token_urlsafe(32)
    async with metrics_api(None, token=token, anchor=anchor) as (_, api):
        missing = await api.get(METRICS)
        wrong = await api.get(METRICS, headers={"Authorization": f"Bearer {token}x"})
        basic = await api.get(METRICS, headers={"Authorization": f"Basic {token}"})
        right = await api.get(METRICS, headers={"Authorization": f"Bearer {token}"})

    assert [missing.status_code, wrong.status_code, basic.status_code] == [401, 401, 401]
    assert missing.headers["www-authenticate"] == "Bearer"
    assert token not in missing.text
    assert right.status_code == 200
    assert "verve_http_in_flight" in right.text


@pytest.mark.parametrize("profile", [AppProfile.DEMO, AppProfile.PROD])
def test_demo_and_prod_refuse_metrics_without_a_token(profile: AppProfile) -> None:
    with pytest.raises(ValidationError) as refused:
        TracingSettings(_env_file=None, app_profile=profile, metrics_enabled=True)

    assert "METRICS_TOKEN is required" in str(refused.value)
    allowed = TracingSettings(
        _env_file=None,
        app_profile=profile,
        metrics_enabled=True,
        metrics_token=SecretStr(secrets.token_urlsafe(32)),
    )
    assert allowed.metrics_enabled
