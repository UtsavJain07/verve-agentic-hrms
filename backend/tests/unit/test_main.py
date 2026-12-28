"""The application factory, its lifespan and the client schema."""

import os
import random
import secrets
import socket
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.telemetry import _asgi as native_telemetry
from opentelemetry import trace
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.pool import NullPool

from testkit import AppRunner, LogCapture, SettingsMaker
from verve import main
from verve.ai.copilot import runs
from verve.ai.copilot.router import router as copilot_router
from verve.ai.guardrails.router import router as guardrail_events_router
from verve.ai.llm import Gateway, GatewayDep
from verve.ai.llm.router import router as ai_usage_router
from verve.core.clock import FrozenClock, SystemClock
from verve.core.config import ANALYTICS_STATEMENT_TIMEOUT_MS, AppProfile, LlmMode, Settings
from verve.core.db import make_engine, make_session_factory
from verve.core.ids import IdFactory
from verve.core.payroll_rules import PayrollRulesDep
from verve.main import client_openapi, create_app
from verve.mcp.router import api_router as mcp_api_router
from verve.mcp.router import mcp_router
from verve.modules.analytics.router import router as analytics_router
from verve.modules.approvals.mcp_actions import McpActionExecutor
from verve.modules.identity.tokens_router import router as tokens_router
from verve.modules.knowledge.ask_router import router as policy_answers_router
from verve.modules.knowledge.router import router as knowledge_router
from verve.modules.payroll.rules import RulesError
from verve.modules.recruiting.fairness_router import router as fairness_router
from verve.modules.recruiting.screening_router import router as screening_router


class ClosedOrder:
    """Stands for the API's tracing: notes, among other steps, when it shuts down."""

    def __init__(self) -> None:
        self.steps: list[str] = []

    def shutdown(self) -> None:
        self.steps.append("tracing shut down")


class ClosedCount:
    """Counts how often a gateway was closed."""

    def __init__(self) -> None:
        self.closed = 0

    async def aclose(self) -> None:
        self.closed += 1


def watched_gateway(monkeypatch: pytest.MonkeyPatch) -> tuple[Gateway, ClosedCount]:
    """A gateway on the fake provider whose closing is counted."""
    gateway, count = Gateway.fake(), ClosedCount()
    monkeypatch.setattr(gateway, "aclose", count.aclose)
    return gateway, count


def watched_disposals(monkeypatch: pytest.MonkeyPatch) -> list[AsyncEngine]:
    """Record every engine that is disposed of, in order."""
    disposed: list[AsyncEngine] = []
    dispose = AsyncEngine.dispose

    async def recorded(engine: AsyncEngine, close: bool = True) -> None:
        disposed.append(engine)
        await dispose(engine, close)

    monkeypatch.setattr(AsyncEngine, "dispose", recorded)
    return disposed


def unreachable_database(make_settings: SettingsMaker, **values: Any) -> Settings:
    """Settings with a database nothing listens on (port 1): the API still starts."""
    return make_settings(
        database_url=f"postgresql://verve_app:{secrets.token_hex(8)}@127.0.0.1:1/verve", **values
    )


def watched_copilot(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record, in order, the copilot's recovery, its supervisor's start and stop, its closing."""
    steps: list[str] = []

    async def recover_expired(sessions: Any, lease_clock: Any) -> int:  # noqa: ARG001
        steps.append("recover")
        return 2

    async def start(supervisor: runs.RunSupervisor) -> None:  # noqa: ARG001
        steps.append("start")

    async def stop(supervisor: runs.RunSupervisor) -> None:  # noqa: ARG001
        steps.append("stop")

    async def aclose(copilot: runs.Copilot) -> None:  # noqa: ARG001
        steps.append("close")

    monkeypatch.setattr(runs, "recover_expired", recover_expired)
    monkeypatch.setattr(runs.RunSupervisor, "start", start)
    monkeypatch.setattr(runs.RunSupervisor, "stop", stop)
    monkeypatch.setattr(runs.Copilot, "aclose", aclose)
    return steps


def test_without_settings_the_app_reads_the_environment() -> None:
    app = create_app()

    assert app.state.settings.app_profile is AppProfile.DEV
    assert app.docs_url == "/docs"


def test_a_given_clock_and_id_factory_are_used(make_settings: SettingsMaker) -> None:
    clock = FrozenClock(date(2030, 1, 7))
    ids = IdFactory(clock, random.Random(1), "custom")

    app = create_app(make_settings(), clock=clock, ids=ids)

    assert app.state.clock is clock
    assert app.state.ids is ids


def test_frozen_settings_give_a_seeded_api_id_stream(app: FastAPI) -> None:
    assert isinstance(app.state.clock, FrozenClock)
    assert app.state.ids.stream == "api"


async def test_docs_and_schema_are_served_in_test(client: httpx.AsyncClient) -> None:
    docs = await client.get("/docs")
    schema = await client.get("/openapi.json")

    assert docs.status_code == 200
    assert docs.headers["content-type"].startswith("text/html")
    assert schema.status_code == 200
    assert "Problem" in schema.json()["components"]["schemas"]


async def test_an_unreachable_database_does_not_stop_the_api_from_starting(
    make_settings: SettingsMaker, run_app: AppRunner, logs: LogCapture, tmp_path: Path
) -> None:
    # Nothing listens on port 1: the startup role check gives up, and readiness reports it.
    settings = make_settings(
        database_url=f"postgresql://verve_app:{secrets.token_hex(8)}@127.0.0.1:1/verve",
        redis_url="redis://127.0.0.1:1/0",
        payroll_rules_dir=tmp_path,
    )
    app = create_app(settings)
    logs.start()

    async with run_app(app):
        assert isinstance(app.state.engine, AsyncEngine)
        assert app.state.sessions is not None
        assert app.state.redis.client is not None
        assert app.state.login_limiter is not None

    (skipped,) = logs.events("startup_role_check_skipped")
    assert skipped["reason"] == "unreachable"
    (started,) = logs.events("api_started")
    assert started["database_configured"] is True
    assert started["redis_configured"] is True
    assert started["migrations_head"] == "0040"
    assert started["clock_frozen"] is False
    assert started["payroll_rules"] == []


async def test_the_lifespan_recovers_runs_before_the_copilot_claims_any_and_stops_it(
    make_settings: SettingsMaker,
    run_app: AppRunner,
    logs: LogCapture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    steps = watched_copilot(monkeypatch)
    app = create_app(unreachable_database(make_settings, agent_max_active_runs=3))
    logs.start()

    async with run_app(app):
        copilot = app.state.copilot
        assert steps == ["recover", "start"]

    assert steps == ["recover", "start", "stop", "close"]
    assert isinstance(copilot, runs.Copilot)
    # The copilot's work takes its connections from the AI requests' own pool.
    assert copilot.deps.sessions is app.state.ai_sessions
    assert copilot.deps.gateway is app.state.gateway
    assert copilot.deps.broker is app.state.broker
    assert copilot.deps.rules is app.state.payroll_rules
    assert copilot.deps.max_active_runs == 3
    assert isinstance(copilot.deps.lease_clock, SystemClock)
    host, pid = socket.gethostname()[: runs.OWNER_HOST_MAX], os.getpid()
    assert copilot.supervisor.owner_id.startswith(f"api:{host}:{pid}:")
    (recovered,) = logs.events("copilot_recovered")
    assert recovered["runs"] == 2
    (started,) = logs.events("api_started")
    assert started["copilot"] is True


async def test_recovery_that_cannot_reach_the_database_does_not_stop_the_api(
    make_settings: SettingsMaker,
    run_app: AppRunner,
    logs: LogCapture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    steps = watched_copilot(monkeypatch)

    async def unreachable(sessions: Any, lease_clock: Any) -> int:  # noqa: ARG001
        raise OSError("connection refused")

    monkeypatch.setattr(runs, "recover_expired", unreachable)
    app = create_app(unreachable_database(make_settings))
    logs.start()

    async with run_app(app):
        pass

    assert steps == ["start", "stop", "close"]
    (skipped,) = logs.events("copilot_recovery_skipped")
    assert (skipped["level"], skipped["reason"]) == ("warning", "unreachable")


async def test_without_a_database_there_is_no_copilot(
    app: FastAPI, run_app: AppRunner, logs: LogCapture, monkeypatch: pytest.MonkeyPatch
) -> None:
    steps = watched_copilot(monkeypatch)

    async with run_app(app):
        assert app.state.copilot is None

    assert steps == []
    (started,) = logs.events("api_started")
    assert started["copilot"] is False


async def test_an_injected_copilot_and_lease_clock_are_used_and_left_to_their_owner(
    settings: Settings, run_app: AppRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    lease_clock = SystemClock()
    sessions: Any = object()
    copilot = runs.build_copilot(
        settings,
        sessions=sessions,
        gateway=Gateway.fake(),
        clock=FrozenClock(date(2026, 10, 26)),
        ids=IdFactory(FrozenClock(date(2026, 10, 26)), random.Random(1), "test"),
        rules=main.load_payroll_rules(None),
        broker=None,
        lease_clock=lease_clock,
        owner_id=runs.owner_id_for("test", 1),
    )
    steps = watched_copilot(monkeypatch)
    app = create_app(settings, lease_clock=lease_clock, copilot=copilot)

    async with run_app(app):
        assert app.state.copilot is copilot
        assert app.state.lease_clock is lease_clock

    assert steps == []


async def test_the_lifespan_queries_the_analytics_views_on_an_engine_without_a_pool(
    make_settings: SettingsMaker, run_app: AppRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    watched_copilot(monkeypatch)
    disposed = watched_disposals(monkeypatch)
    app = create_app(unreachable_database(make_settings))

    async with run_app(app):
        analytics = app.state.analytics_sessions
        engine = analytics.kw["bind"]
        assert isinstance(engine.pool, NullPool)
        assert engine is not app.state.engine
        async with analytics() as session:
            assert session.info["statement_timeout_ms"] == ANALYTICS_STATEMENT_TIMEOUT_MS
            assert session.info["clock"] is app.state.clock
        assert disposed == []

    assert disposed == [engine, app.state.ai_engine, app.state.engine]


async def test_an_injected_analytics_factory_is_used_and_left_to_its_owner(
    make_settings: SettingsMaker, run_app: AppRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    watched_copilot(monkeypatch)
    settings = unreachable_database(make_settings)
    assert settings.database_url is not None
    engine = make_engine(settings.database_url.get_secret_value(), pooled=False)
    clock = FrozenClock(date(2026, 10, 26))
    sessions = make_session_factory(
        engine, clock=clock, ids=IdFactory(clock, random.Random(1), "test")
    )
    disposed = watched_disposals(monkeypatch)
    app = create_app(settings, analytics_sessions=sessions)

    async with run_app(app):
        assert app.state.analytics_sessions is sessions

    assert engine not in disposed
    await engine.dispose()


async def test_without_a_signing_key_the_api_warns_that_sessions_are_temporary(
    app: FastAPI, run_app: AppRunner, logs: LogCapture
) -> None:
    async with run_app(app):
        pass

    (warning,) = logs.events("jwt_secret_ephemeral")
    assert warning["level"] == "warning"
    assert len(app.state.jwt_secret.get_secret_value()) >= 32


async def test_a_configured_signing_key_is_used(
    make_settings: SettingsMaker, anchor: date, run_app: AppRunner, logs: LogCapture
) -> None:
    key = secrets.token_urlsafe(48)
    app = create_app(
        make_settings(app_profile=AppProfile.TEST, app_anchor_date=anchor, jwt_secret=key)
    )
    logs.start()

    async with run_app(app):
        pass

    assert app.state.jwt_secret.get_secret_value() == key
    assert not logs.events("jwt_secret_ephemeral")
    assert key not in logs.text


async def test_the_lifespan_without_a_database_or_redis(
    app: FastAPI, run_app: AppRunner, logs: LogCapture
) -> None:
    async with run_app(app):
        assert app.state.engine is None
        assert app.state.sessions is None
        assert app.state.analytics_sessions is None
        assert app.state.redis.client is None

    (started,) = logs.events("api_started")
    assert started["database_configured"] is False
    assert started["profile"] == "test"


async def test_the_api_loads_the_payroll_rules_at_startup_for_its_routes(
    make_settings: SettingsMaker, anchor: date, run_app: AppRunner, tmp_path: Path
) -> None:
    app = create_app(
        make_settings(
            app_profile=AppProfile.TEST, app_anchor_date=anchor, payroll_rules_dir=tmp_path
        )
    )

    @app.get("/rules-probe")
    async def rules_probe(rules: PayrollRulesDep) -> dict[str, list[str]]:
        return {"years": list(rules.years)}

    async with run_app(app) as client:
        response = await client.get("/rules-probe")

    assert response.json() == {"years": []}
    assert app.state.payroll_rules.years == ()


async def test_the_api_refuses_to_start_with_an_invalid_rules_file(
    make_settings: SettingsMaker, anchor: date, run_app: AppRunner, logs: LogCapture, tmp_path: Path
) -> None:
    (tmp_path / "FY2026-27.yaml").write_text("fy: [2026-27\n", encoding="utf-8")
    app = create_app(
        make_settings(
            app_profile=AppProfile.TEST, app_anchor_date=anchor, payroll_rules_dir=tmp_path
        )
    )
    logs.start()

    with pytest.raises(RulesError, match=r"FY2026-27\.yaml") as refused:
        async with run_app(app):
            pytest.fail("the API must not start")

    (invalid,) = logs.events("payroll_rules_invalid")
    assert invalid["level"] == "critical"
    assert invalid["detail"] == str(refused.value)
    assert invalid["folder"] == str(tmp_path)
    assert not logs.events("api_started")


async def test_the_lifespan_builds_the_gateway_from_the_settings_and_closes_it(
    make_settings: SettingsMaker,
    anchor: date,
    run_app: AppRunner,
    monkeypatch: pytest.MonkeyPatch,
    logs: LogCapture,
) -> None:
    gateway, count = watched_gateway(monkeypatch)
    built: list[dict[str, Any]] = []

    def from_settings(settings: Any, **parts: Any) -> Gateway:
        built.append({"settings": settings, **parts})
        return gateway

    monkeypatch.setattr(main, "gateway_from_settings", from_settings)
    settings = make_settings(
        app_profile=AppProfile.TEST, app_anchor_date=anchor, llm_mode=LlmMode.FAKE
    )
    app = create_app(settings)
    logs.start()

    async with run_app(app):
        assert app.state.gateway is gateway
        assert count.closed == 0

    assert count.closed == 1
    assert built == [{"settings": settings, "sessions": None, "redis": app.state.redis}]
    (started,) = logs.events("api_started")
    assert started["llm_mode"] == "fake"


async def test_an_injected_gateway_is_used_and_left_to_its_owner(
    settings: Settings, run_app: AppRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    gateway, count = watched_gateway(monkeypatch)
    app = create_app(settings, gateway=gateway)

    async with run_app(app):
        assert app.state.gateway is gateway

    assert count.closed == 0


async def test_routes_reach_the_apps_gateway(settings: Settings, run_app: AppRunner) -> None:
    app = create_app(settings.model_copy(update={"llm_mode": LlmMode.FAKE}))

    @app.get("/gateway-probe")
    async def gateway_probe(gateway: GatewayDep) -> dict[str, str | None]:
        return {"embedding": gateway.embedding_model(), "reranker": gateway.reranker_model()}

    async with run_app(app) as client:
        response = await client.get("/gateway-probe")

    assert response.json() == {"embedding": "fake/hash-384-v1", "reranker": "fake/lexical-v1"}


def test_the_copilot_router_is_registered_with_its_prefix() -> None:
    assert copilot_router in main.API_ROUTERS
    assert (copilot_router.prefix, copilot_router.tags) == ("/copilot", ["copilot"])


def test_the_screening_fairness_and_analytics_routers_are_registered_with_their_prefixes() -> None:
    assert all(
        router in main.API_ROUTERS
        for router in (screening_router, fairness_router, analytics_router)
    )
    assert (screening_router.prefix, screening_router.tags) == ("/recruiting", ["recruiting"])
    assert (fairness_router.prefix, fairness_router.tags) == ("/recruiting", ["recruiting"])
    assert (analytics_router.prefix, analytics_router.tags) == ("/analytics", ["analytics"])


def test_the_knowledge_and_ai_usage_routers_are_registered_with_their_prefixes() -> None:
    assert all(
        router in main.API_ROUTERS
        for router in (knowledge_router, policy_answers_router, ai_usage_router)
    )
    assert (knowledge_router.prefix, knowledge_router.tags) == ("/knowledge", ["knowledge"])
    assert (policy_answers_router.prefix, policy_answers_router.tags) == (
        "/knowledge",
        ["knowledge"],
    )
    assert (ai_usage_router.prefix, ai_usage_router.tags) == ("/admin/ai-usage", ["admin"])
    assert {"create_document", "upload_document_version"} <= main.UPLOAD_ROUTES


def test_the_client_schema_keeps_api_and_health_paths_only(app: FastAPI) -> None:
    @app.get("/internal/ping")
    async def internal_ping() -> None:
        return None

    schema = client_openapi(app)

    assert "/internal/ping" not in schema["paths"]
    assert {"/meta", "/health/live", "/health/ready", "/people"} <= set(schema["paths"])
    assert not any(path.startswith("/api/") for path in schema["paths"])
    assert schema["servers"] == [{"url": "/api/proxy"}]
    assert "/api/v1/meta" in app.openapi()["paths"]
    assert "servers" not in app.openapi()


def test_operation_ids_are_route_names(app: FastAPI) -> None:
    paths = app.openapi()["paths"]

    assert paths["/api/v1/meta"]["get"]["operationId"] == "get_meta"
    assert paths["/health/ready"]["get"]["operationId"] == "health_ready"


def test_the_mcp_token_and_guardrail_routers_are_registered_with_their_prefixes(
    app: FastAPI,
) -> None:
    assert all(
        router in main.API_ROUTERS
        for router in (tokens_router, mcp_api_router, guardrail_events_router)
    )
    assert mcp_router not in main.API_ROUTERS
    assert (tokens_router.prefix, mcp_api_router.prefix) == ("/me/tokens", "/me/mcp")
    assert guardrail_events_router.prefix == "/admin/guardrail-events"
    # The MCP endpoint and its metadata sit outside the API's prefix and its schema.
    assert [
        app.url_path_for(name)
        for name in ("mcp", "mcp_resource_metadata", "mcp_resource_metadata_root")
    ] == [
        "/mcp",
        "/.well-known/oauth-protected-resource/mcp",
        "/.well-known/oauth-protected-resource",
    ]
    assert not {path for path in app.openapi()["paths"] if "mcp" in path} - {
        "/api/v1/me/mcp",
        "/api/v1/me/mcp/activity",
    }


def test_the_approvals_inbox_reaches_mcp_execution_through_the_apps_state(app: FastAPI) -> None:
    assert isinstance(app.state.mcp, McpActionExecutor)


async def test_fastapis_own_telemetry_stays_off_even_with_a_tracer_provider_in_place(
    app: FastAPI, run_app: AppRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    traced: list[str] = []

    async def recorded(
        self: object,  # noqa: ARG001
        *,
        app: Any,
        scope: Any,
        receive: Any,
        send: Any,
        **_: Any,
    ) -> None:
        traced.append(scope["path"])
        await app(scope, receive, send)

    # Any provider other than OpenTelemetry's placeholder counts as configured.
    monkeypatch.setattr(trace, "get_tracer_provider", object)
    monkeypatch.setattr(native_telemetry.NativeTelemetry, "__call__", recorded)
    plain = FastAPI()

    @plain.get("/plain")
    async def plain_route() -> None:
        return None

    async with run_app(app) as client:
        assert (await client.get("/health/live")).status_code == 200
    async with run_app(plain) as client:
        assert (await client.get("/plain")).status_code == 200

    assert main.NATIVE_TELEMETRY_OFF == {
        "tracing": False,
        "metrics": False,
        "logs": False,
        "auto_configure": False,
    }
    # Only the app with FastAPI's defaults went through its telemetry.
    assert traced == ["/plain"]


async def test_the_lifespan_traces_from_before_the_gateway_and_shuts_tracing_down_last(
    make_settings: SettingsMaker,
    run_app: AppRunner,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    gateway, order = Gateway.fake(), ClosedOrder()
    configured: list[tuple[Settings, str]] = []

    def tracing(settings: Settings, service: str) -> ClosedOrder:
        configured.append((settings, service))
        order.steps.append("tracing configured")
        return order

    def from_settings(settings: Any, **parts: Any) -> Gateway:  # noqa: ARG001
        order.steps.append("gateway built")
        return gateway

    async def close() -> None:
        order.steps.append("gateway closed")

    monkeypatch.setattr(gateway, "aclose", close)
    monkeypatch.setattr(main, "configure_tracing", tracing)
    monkeypatch.setattr(main, "gateway_from_settings", from_settings)
    settings = make_settings(trace_dir=tmp_path)
    app = create_app(settings)

    async with run_app(app):
        assert app.state.tracing is order

    assert configured == [(settings, "verve-api")]
    assert order.steps == [
        "tracing configured",
        "gateway built",
        "gateway closed",
        "tracing shut down",
    ]


async def test_no_tracer_provider_is_ever_made_global(
    make_settings: SettingsMaker, run_app: AppRunner, tmp_path: Path
) -> None:
    app = create_app(make_settings(trace_dir=tmp_path))

    async with run_app(app) as client:
        assert (await client.get("/health/live")).status_code == 200

    assert isinstance(trace.get_tracer_provider(), trace.ProxyTracerProvider)
