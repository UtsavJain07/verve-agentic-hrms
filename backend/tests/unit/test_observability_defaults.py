"""What telemetry and the resilience switches do while off: nothing, under their final names.

A root span behaves as any span without a trace folder; metrics record nothing and the API serves
no `/metrics`; the AI bulkhead hands out places without waiting and holds none for a caller that
is not signed in; a busy refusal tells the client when to retry; an empty `INFRA_FAULTS` acts out
nothing. These check the shapes the later code keeps, not the behaviour it adds.
"""

import random
import secrets
import uuid
from dataclasses import FrozenInstanceError
from datetime import date
from http import HTTPStatus
from pathlib import Path
from typing import Annotated, Any, cast

import httpx
import pytest
from fastapi import Depends, FastAPI

from testkit import AppRunner, SettingsMaker, bearer
from verve import metrics as metrics_package
from verve.ai.tracing import SpanHandle, root_span
from verve.core.bulkhead import AiBulkhead, AiKind, ai_slot, get_bulkhead
from verve.core.clock import FrozenClock
from verve.core.config import AppProfile, Settings, TracingSettings
from verve.core.db import DB_LATENCY_KEY, make_engine, make_session_factory
from verve.core.errors import AI_BUSY_RETRY_AFTER_SECONDS, AiBusy
from verve.core.ids import IdFactory
from verve.core.infra_faults import (
    MAX_DB_LATENCY_MS,
    NO_INFRA_FAULTS,
    InfraFaults,
    parse_infra_faults,
)
from verve.core.redis import RedisConnector, RedisStatus
from verve.core.security import Principal, Role
from verve.main import create_app
from verve.metrics import INSTRUMENT_NAMES, NO_METRICS, configure_metrics, metrics
from verve.ops.evals import LoadResult, load_reports


@pytest.fixture
def app(app: FastAPI) -> FastAPI:
    held: list[AiKind] = []
    app.state.held = held

    @app.get("/test/busy")
    async def refuse_as_busy() -> None:
        raise AiBusy

    @app.get("/test/slot", dependencies=[ai_slot(AiKind.POLICY_ANSWER)])
    async def hold_a_place(bulkhead: Annotated[AiBulkhead, Depends(get_bulkhead)]) -> None:
        assert bulkhead is app.state.bulkhead

    return app


def test_a_root_span_without_a_trace_folder_is_a_span_that_records_nothing() -> None:
    trace_id = uuid.uuid4()

    with root_span("copilot.run", trace_id=trace_id, **{"verve.run_id": str(trace_id)}) as handle:
        assert isinstance(handle, SpanHandle)
        handle.set(**{"verve.status": "ok"})
        handle.error("ToolError")
    with pytest.raises(LookupError), root_span("mcp.request", trace_id=trace_id):
        raise LookupError


@pytest.mark.parametrize("service", ["verve-api", "verve-worker"])
def test_metrics_off_configure_nothing_and_record_nothing(service: Any) -> None:
    settings = TracingSettings(_env_file=None)

    assert not settings.metrics_enabled
    assert configure_metrics(settings, service) is None
    assert metrics() is NO_METRICS
    metrics().job_run("verve.notify", "succeeded", 0.25)
    metrics().guardrail_event("leakage", "block")
    assert metrics().render() == b""
    metrics().shutdown()


def test_the_instruments_have_fixed_names_under_verve() -> None:
    assert len(INSTRUMENT_NAMES) == len(set(INSTRUMENT_NAMES)) == 22
    assert all(name.startswith("verve_") for name in INSTRUMENT_NAMES)
    assert all(not name.endswith("_total") for name in INSTRUMENT_NAMES)
    assert metrics_package.JOB_RUNS in INSTRUMENT_NAMES
    assert metrics_package.GUARDRAIL_EVENTS in INSTRUMENT_NAMES


async def test_with_metrics_off_the_api_has_no_metrics_route(client: httpx.AsyncClient) -> None:
    fetched, posted = await client.get("/metrics"), await client.post("/metrics")

    # The answers of a path no route serves.
    assert (fetched.status_code, posted.status_code) == (404, 404)
    assert "detail" not in fetched.json()


async def test_with_metrics_on_the_metrics_route_is_served_outside_the_schema(
    make_settings: SettingsMaker, run_app: AppRunner, anchor: Any
) -> None:
    settings = make_settings(
        app_profile=AppProfile.TEST, app_anchor_date=anchor, metrics_enabled=True
    )
    app = create_app(settings)

    assert all("metrics" not in path for path in app.openapi()["paths"])
    async with run_app(app) as client:
        fetched, posted = await client.get("/metrics"), await client.post("/metrics")
    # Prometheus's text format, and only to GET.
    assert fetched.status_code == 200
    assert fetched.headers["content-type"] == "text/plain; version=0.0.4; charset=utf-8"
    assert posted.status_code == 405


def test_the_metrics_worker_starts_without_doing_anything() -> None:
    from verve.metrics import worker  # noqa: PLC0415 - loaded only while metrics are on

    assert worker.start(TracingSettings(_env_file=None)) is None


def test_the_metrics_worker_closes_a_connection_idle_for_10_seconds() -> None:
    from verve.metrics import worker  # noqa: PLC0415 - loaded only while metrics are on

    handler = worker._handler(cast(Any, None))
    assert handler.timeout == worker.HANDLER_TIMEOUT_SECONDS == 10


async def test_a_busy_refusal_is_a_503_with_a_retry_after(client: httpx.AsyncClient) -> None:
    error = AiBusy()

    response = await client.get("/test/busy")

    assert (error.status, error.slug, error.retry_after) == (503, "ai-busy", 5)
    assert (
        error.headers == {"Retry-After": "5"} == {"Retry-After": str(AI_BUSY_RETRY_AFTER_SECONDS)}
    )
    assert response.status_code == HTTPStatus.SERVICE_UNAVAILABLE
    assert response.headers["retry-after"] == "5"
    assert response.json()["type"] == "urn:verve:problem:ai-busy"


def test_every_kind_of_model_backed_request_has_a_name() -> None:
    assert [kind.value for kind in AiKind] == ["copilot", "policy_answer", "analytics", "mcp_tool"]


async def test_the_bulkhead_hands_out_a_place_and_takes_it_back(settings: Settings) -> None:
    bulkhead = AiBulkhead(settings)

    for kind in AiKind:
        async with bulkhead.slot(kind):
            pass
    with pytest.raises(LookupError):
        async with bulkhead.slot(AiKind.COPILOT):
            raise LookupError


async def test_a_place_is_held_only_for_a_signed_in_caller(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    caller = Principal(user_id=uuid.uuid4(), employee_id=uuid.uuid4(), role=Role.EMPLOYEE)

    assert (await client.get("/test/slot")).status_code == 401
    assert (await client.get("/test/slot", headers=bearer(app, caller))).status_code == 200
    assert isinstance(app.state.bulkhead, AiBulkhead)


def test_no_infra_faults_act_out_nothing() -> None:
    assert not NO_INFRA_FAULTS
    assert InfraFaults(redis_down=False, db_latency_ms=0) == NO_INFRA_FAULTS
    assert InfraFaults(redis_down=True)
    assert InfraFaults(db_latency_ms=200)
    assert MAX_DB_LATENCY_MS == 5000
    with pytest.raises(FrozenInstanceError):
        NO_INFRA_FAULTS.redis_down = True  # type: ignore[misc]


@pytest.mark.parametrize("text", [None, "", "  "])
def test_empty_infra_faults_parse_to_none(text: str | None) -> None:
    assert parse_infra_faults(text) == NO_INFRA_FAULTS


def test_settings_without_infra_faults_leave_the_pools_and_redis_alone(settings: Settings) -> None:
    assert settings.infra_faults.db_latency_ms == 0
    assert not settings.infra_faults.redis_down


async def test_redis_down_fails_a_configured_redis_and_leaves_a_missing_one_disabled() -> None:
    down = RedisConnector("redis://redis.example.com:6379/0", faults=InfraFaults(redis_down=True))
    missing = RedisConnector(None, faults=InfraFaults(redis_down=True))

    try:
        # The fault's address is a socket path that cannot exist: no connection is attempted.
        assert (await down.ping()).status is RedisStatus.ERROR
        assert (await missing.ping()).status is RedisStatus.DISABLED
    finally:
        await down.aclose()
        await missing.aclose()


async def test_a_db_latency_fault_is_carried_by_the_sessions_and_nothing_without_one() -> None:
    engine = make_engine(f"postgresql://verve_app:{secrets.token_hex(8)}@127.0.0.1:1/verve")
    clock = FrozenClock(date(2026, 10, 26))
    ids = IdFactory(clock, random.Random(1), "test")
    try:
        slow = make_session_factory(engine, clock=clock, ids=ids, db_latency_ms=200)
        plain = make_session_factory(engine, clock=clock, ids=ids)
        async with slow() as slow_session, plain() as plain_session:
            assert slow_session.info[DB_LATENCY_KEY] == 200
            assert DB_LATENCY_KEY not in plain_session.info
    finally:
        await engine.dispose()


async def test_loading_reports_says_what_it_loaded_and_skipped(tmp_path: Path) -> None:
    # The session is the caller's, inside its transaction; an empty folder needs none of it.
    session: Any = object()

    result = await load_reports(tmp_path, session, if_changed=True)

    assert result == LoadResult(loaded=0, skipped=0)
