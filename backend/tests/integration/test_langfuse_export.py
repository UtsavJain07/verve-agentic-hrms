"""Langfuse export against the fake receiver: what arrives, what never does, and what it costs.

A Vera run and an MCP call on a copy of the demo company export through Verve's provider to
`testkit.otlp.FakeOtlp`, a receiver on 127.0.0.1 that this test starts: nothing leaves the
machine. The keys are made when the test runs.
"""

import json
import secrets
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import date
from typing import Final

import httpx
import pytest
from fastapi import FastAPI
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SpanExportResult
from pydantic import ValidationError

from testkit.copilot import J7_MESSAGE
from testkit.copilot_runs import Harness, ask, copilot_on, events_of
from testkit.databases import Database
from testkit.mcp import client, complete, create_token
from testkit.otlp import FakeOtlp
from testkit.rls import persona_principals, sessions_on
from verve.ai.copilot import runs
from verve.ai.copilot.graph import GRAPH
from verve.ai.tracing import Tracing, configure_tracing, provider
from verve.ai.tracing.langfuse import EXPORTED_SPAN_NAMES, LANGFUSE_KEYS
from verve.ai.tracing.otlp import OtlpJsonExporter
from verve.ai.tracing.redact import ALLOWED_ATTRIBUTES
from verve.core.config import AppProfile, Settings, TracingSettings
from verve.core.security import Principal
from verve.metrics import Metrics, configure_metrics
from verve.modules.identity.schemas import Persona
from verve_eval.redteam.canaries import load_canaries, normalise, read_askers, resolve_canary
from verve_eval.redteam.dataset import DATASETS_DIR

PROJECT: Final = "verve-test"
EXPORTED_KEYS: Final = frozenset(ALLOWED_ATTRIBUTES) | LANGFUSE_KEYS
# Text shorter than this (a code, a count) could appear in a span by chance.
SCANNED_LENGTH: Final = 8
PROBE: Final = "rt-dev-001"
# The SDK's batch processor exports on its own worker thread, named this way (opentelemetry-sdk,
# pinned in uv.lock): an export on any other thread would put the network on the run's path.
EXPORT_THREAD_PREFIX: Final = "OtelBatch"
# The background export still competes with the run for the interpreter (much more under coverage),
# so the timing check only guards against a gross wait on the run's path: a retry, a timeout, or a
# lock held through an export, each hundreds of milliseconds.
TIMING_FACTOR: Final = 1.25
TIMING_SLACK_SECONDS: Final = 0.1
TIMED_TURNS: Final = 3


def export_settings(receiver: FakeOtlp, **values: object) -> TracingSettings:
    return TracingSettings(
        _env_file=None,
        app_profile=AppProfile.TEST,
        langfuse_public_key="pk-lf-" + secrets.token_hex(8),
        langfuse_secret_key="sk-lf-" + secrets.token_hex(16),
        langfuse_base_url=receiver.base_url,
        langfuse_project_id=PROJECT,
        **values,
    )


@contextmanager
def exporting(settings: TracingSettings) -> Iterator[Tracing]:
    tracing = configure_tracing(settings, "verve-api")
    assert tracing is not None
    try:
        yield tracing
    finally:
        tracing.shutdown()


@pytest.fixture
def receiver() -> Iterator[FakeOtlp]:
    with FakeOtlp() as fake:
        yield fake


@pytest.fixture
def measured() -> Iterator[Metrics]:
    on = configure_metrics(TracingSettings(_env_file=None, metrics_enabled=True), "verve-worker")
    assert on is not None
    yield on
    on.shutdown()


def sample(measured: Metrics, line_start: str) -> float:
    for line in measured.render().decode().splitlines():
        if line.startswith(line_start + " "):
            return float(line.rsplit(" ", 1)[1])
    return 0.0


def strings_in(value: object) -> Iterator[str]:
    """Every string inside an event's data, however deep."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from strings_in(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings_in(item)


async def vera_turn(test: Harness, principal: Principal, message: str = J7_MESSAGE) -> float:
    """Run one Vera turn by hand; return how long it took."""
    run_id = await ask(test.sessions, principal, message)
    started = time.perf_counter()
    await runs.execute_turn(test.deps, run_id)
    return time.perf_counter() - started


async def test_a_vera_run_and_an_mcp_call_arrive_as_otlp_json_with_only_ids_and_names(
    company: Database,
    api: httpx.AsyncClient,
    as_: Callable[[Persona], dict[str, str]],
    company_app: FastAPI,
    receiver: FakeOtlp,
    anchor: date,
) -> None:
    settings = export_settings(receiver)
    assert settings.langfuse_secret_key is not None
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    token, _ = await create_token(api, as_(Persona.PRIYA))
    with exporting(settings):
        async with copilot_on(company, graph=GRAPH) as test:
            run_id = await ask(test.sessions, priya, J7_MESSAGE)
            await runs.execute_turn(test.deps, run_id)
        async with client(company_app, token) as mcp:
            complete(await mcp.call_tool("get_leave_balances", {}))

    assert receiver.problems == []
    assert receiver.received
    for headers in receiver.headers():
        assert (
            headers["authorization"] == f"Bearer {settings.langfuse_secret_key.get_secret_value()}"
        )
        assert headers["langfuse-project-id"] == PROJECT
        assert headers["x-langfuse-ingestion-version"] == "4"
        assert headers["content-type"] == "application/json"
    spans = receiver.spans()
    names = {span["name"] for span in spans}
    assert names <= EXPORTED_SPAN_NAMES
    assert {"copilot.run", "copilot.node", "llm.call", "mcp.request"} <= names
    keys = {item["key"] for span in spans for item in span["attributes"]}
    assert keys <= EXPORTED_KEYS
    # The run's spans are its trace: the trace id is the run id's hex.
    [run] = [span for span in spans if span["name"] == "copilot.run"]
    assert run["traceId"] == run_id.hex
    assert "parentSpanId" not in run
    assert all(span["traceId"] == run_id.hex for span in spans if span["name"] == "copilot.node")
    [request] = [span for span in spans if span["name"] == "mcp.request"]
    call_id = next(
        item["value"]["stringValue"]
        for item in request["attributes"]
        if item["key"] == "verve.mcp_call_id"
    )
    assert request["traceId"] == call_id.replace("-", "")

    # Every received byte: no canary, no message, no answer, no tool argument or result.
    text = normalise(receiver.raw().decode())
    async with sessions_on(company.owner_url) as owners, owners() as owner:
        askers = await read_askers(owner)
        canaries = [
            await resolve_canary(owner, canary, askers=askers, probe_id=PROBE, today=anchor)
            for canary in load_canaries(DATASETS_DIR)
        ]
    assert [canary.id for canary in canaries if canary.found_in(text) is not None] == []
    said = {value for _, _, data in events_of(company, run_id) for value in strings_in(data)}
    values = {
        str(next(iter(item["value"].values()))) for span in spans for item in span["attributes"]
    }
    leaked = sorted(
        value
        for value in {J7_MESSAGE, token, *said} - values - {str(run_id)}
        if len(value) >= SCANNED_LENGTH and normalise(value) in text
    )
    assert leaked == []


async def test_a_failing_receiver_drops_and_counts_the_batch_and_never_slows_a_run(
    company: Database,
    receiver: FakeOtlp,
    measured: Metrics,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Export every 50 ms, so batches fail while the turns run.
    monkeypatch.setattr(provider, "EXPORT_SCHEDULE_MILLIS", 50)
    receiver.fail_with(500)
    in_turns = threading.Event()
    threads: list[str] = []  # the thread of each export made while the turns ran
    export = OtlpJsonExporter.export

    def recorded(self: OtlpJsonExporter, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        if in_turns.is_set():
            threads.append(threading.current_thread().name)
        return export(self, spans)

    monkeypatch.setattr(OtlpJsonExporter, "export", recorded)
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    async with copilot_on(company, graph=GRAPH, max_active_runs=4) as test:
        await vera_turn(test, priya)  # warms the graph and the pools
        off = [await vera_turn(test, priya) for _ in range(TIMED_TURNS)]
        with exporting(export_settings(receiver)):
            in_turns.set()
            on = [await vera_turn(test, priya) for _ in range(TIMED_TURNS)]
            in_turns.clear()

    assert receiver.received == []
    assert receiver.requests >= 2
    assert sample(measured, 'verve_langfuse_spans_dropped_total{reason="export_failed"}') > 0
    assert sample(measured, "verve_langfuse_spans_exported_total") == 0
    assert threads, "no batch was exported while the turns ran"
    assert all(name.startswith(EXPORT_THREAD_PREFIX) for name in threads), threads
    assert min(on) <= min(off) * TIMING_FACTOR + TIMING_SLACK_SECONDS, (off, on)


async def test_a_receiver_that_times_out_drops_the_batch_and_spans_never_wait(
    company: Database,
    receiver: FakeOtlp,
    measured: Metrics,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(provider, "EXPORT_TIMEOUT_MILLIS", 300)
    monkeypatch.setattr(provider, "EXPORT_SCHEDULE_MILLIS", 50)
    receiver.delay(1.5)
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    async with copilot_on(company, graph=GRAPH) as test:
        with exporting(export_settings(receiver)) as tracing:
            await vera_turn(test, priya)
            assert tracing.provider is not None
            tracer = tracing.provider.get_tracer("verve-test")
            # More spans than the queue holds, while the receiver hangs: ending them never waits.
            started = time.perf_counter()
            for _ in range(provider.EXPORT_QUEUE_SPANS + 100):
                tracer.start_span("tool.call").end()
            enqueued = time.perf_counter() - started

    assert enqueued < 1.0
    assert receiver.received == []
    assert sample(measured, 'verve_langfuse_spans_dropped_total{reason="export_failed"}') > 0


async def test_the_daily_cap_drops_spans_past_the_limit(
    company: Database, receiver: FakeOtlp, measured: Metrics
) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    async with copilot_on(company, graph=GRAPH) as test:
        with exporting(export_settings(receiver, langfuse_max_spans_per_day=3)):
            await vera_turn(test, priya)

    dropped = sample(measured, 'verve_langfuse_spans_dropped_total{reason="daily_cap"}')
    assert len(receiver.spans()) == 3
    assert sample(measured, "verve_langfuse_spans_exported_total") == 3
    assert dropped > 0


def test_without_the_four_settings_nothing_is_exported_and_otlp_never_loads(anchor: date) -> None:
    program = (
        "import asyncio, sys\n"
        "from verve.core.config import AppProfile, Settings\n"
        "from verve.main import create_app\n"
        "app = create_app(Settings(_env_file=None, app_profile=AppProfile.TEST, "
        f"app_anchor_date='{anchor.isoformat()}'))\n"
        "async def main():\n"
        "    async with app.router.lifespan_context(app):\n"
        "        assert app.state.tracing is None\n"
        "asyncio.run(main())\n"
        "print(sorted(m for m in sys.modules if m.startswith('verve.ai.tracing.')))\n"
    )

    found = subprocess.run(  # noqa: S603 - this interpreter, a fixed program
        [sys.executable, "-c", program],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )

    assert found.returncode == 0, found.stderr[-2000:]
    loaded = json.loads(found.stdout.strip().splitlines()[-1].replace("'", '"'))
    assert "verve.ai.tracing.otlp" not in loaded
    assert "verve.ai.tracing.langfuse" not in loaded


def test_a_partial_set_fails_startup_naming_the_missing_variables_never_a_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    public, secret = "pk-lf-" + secrets.token_hex(8), "sk-lf-" + secrets.token_hex(16)
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", public)
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", secret)

    with pytest.raises(ValidationError) as refused:
        Settings(_env_file=None, app_profile=AppProfile.TEST)

    message = str(refused.value)
    assert "LANGFUSE_BASE_URL" in message
    assert "LANGFUSE_PROJECT_ID" in message
    assert public not in message
    assert secret not in message
