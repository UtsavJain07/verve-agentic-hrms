"""The API application factory.

`create_app()` wires settings, logging, the clock, ids, credentials, middleware, error handlers
and routes. The lifespan loads the payroll rules, refusing to start if a rules file is invalid,
then creates the database engine, the Redis connector, the realtime broker and the AI gateway
(unless one was handed to `create_app`); all connect lazily, so the API starts, and reports
itself not ready, while the database is down. When the database is up, the lifespan first checks
that the API's role cannot bypass row-level security, and refuses to start if it can.

Questions asked of the analytics views run on a third engine, which keeps no pool, with its own
session factory (unless one was handed to `create_app`). Model-backed requests (the assistant's
runs, policy answers, Ask your data's records) take their connections from a second, smaller
pool (`app.state.ai_sessions`), and hold a place of the AI bulkhead (`app.state.bulkhead`) while
they are served, so a burst of them cannot starve the rest of the API.

The assistant's runs execute inside the API process. With a database configured, the lifespan
builds the copilot (unless one was handed to `create_app`), marks the runs a previous process left
behind as interrupted, and only then starts the supervisor that claims queued runs; on shutdown it
stops the supervisor, finishing nothing, so a run still in flight is recovered later.

The MCP server's endpoint (`/mcp`) and its metadata are mounted without the API's prefix and
left out of the OpenAPI schema. FastAPI's own telemetry stays off: it would record request
attributes, query strings included, on whatever tracer provider is global. Verve's tracing
(`verve.ai.tracing`) is configured by the lifespan before the gateway, never installed as the
global provider, and shut down last. Metrics (`METRICS_ENABLED`, off by default) are configured
beside it and shut down after it; only while they are on is `/metrics` served, and only then is
any module under `verve.metrics.` imported. Planted regressions (`VERVE_PLANTED`, dev and test
only) are set at startup and logged loudly.

Background jobs run in a separate process, `verve worker`; the API only records events.
"""

import asyncio
import copy
import os
import secrets
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Final

import structlog
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.telemetry import TelemetryConfig
from pydantic import SecretStr
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from verve import __version__
from verve.ai.copilot import runs
from verve.ai.copilot.router import router as copilot_router
from verve.ai.guardrails.router import router as guardrail_events_router
from verve.ai.llm import Gateway, gateway_from_settings
from verve.ai.llm.router import router as ai_usage_router
from verve.ai.quality.router import router as quality_router
from verve.ai.tracing import configure_tracing
from verve.core.broker import broker_for
from verve.core.bulkhead import AiBulkhead
from verve.core.clock import Clock, SystemClock, clock_from_settings
from verve.core.config import ANALYTICS_STATEMENT_TIMEOUT_MS, Settings
from verve.core.db import make_ai_engine, make_engine, make_session_factory
from verve.core.errors import document_problem_responses, register_error_handlers
from verve.core.ids import IdFactory, ids_from_settings
from verve.core.infra_faults import announce_infra_faults
from verve.core.logging import configure_logging
from verve.core.middleware import (
    DEFAULT_BODY_LIMIT,
    BodyLimitMiddleware,
    RequestContextMiddleware,
    SecurityHeadersMiddleware,
)
from verve.core.payroll_rules import load_payroll_rules
from verve.core.planted import configure_planted, reset_planted
from verve.core.ratelimit import LoginLimiter, RateLimiter, limiter_clock
from verve.core.redis import RedisConnector
from verve.core.security import PasswordHasher
from verve.mcp.confirm import McpExecutor
from verve.mcp.router import MCP_PATH, mcp_router
from verve.mcp.router import api_router as mcp_api_router
from verve.metrics import configure_metrics
from verve.modules.admin.router import router as jobs_admin_router
from verve.modules.analytics.router import router as analytics_router
from verve.modules.approvals.router import router as approvals_router
from verve.modules.audit.router import router as audit_router
from verve.modules.comms.router import router as announcements_router
from verve.modules.dashboard.router import router as dashboard_router
from verve.modules.files.limits import UPLOAD_BODY_LIMIT
from verve.modules.identity.admin_router import router as admin_router
from verve.modules.identity.router import router as auth_router
from verve.modules.identity.tokens_router import router as tokens_router
from verve.modules.knowledge.ask_router import router as policy_answers_router
from verve.modules.knowledge.router import router as knowledge_router
from verve.modules.leave.router import availability_router
from verve.modules.leave.router import router as leave_router
from verve.modules.notifications.router import STREAM_LIFETIME
from verve.modules.notifications.router import router as notifications_router
from verve.modules.onboarding.hire_router import router as hire_router
from verve.modules.onboarding.router import router as onboarding_router
from verve.modules.org.grades import router as grades_router
from verve.modules.org.router import org_router
from verve.modules.org.router import router as people_router
from verve.modules.payroll.bank import router as bank_changes_router
from verve.modules.payroll.router import router as payroll_router
from verve.modules.payroll.structures import router as salary_structures_router
from verve.modules.performance.router import router as performance_router
from verve.modules.recruiting.careers_router import router as careers_router
from verve.modules.recruiting.fairness_router import router as fairness_router
from verve.modules.recruiting.resume_router import router as resume_router
from verve.modules.recruiting.router import router as recruiting_router
from verve.modules.recruiting.screening_router import router as screening_router
from verve.modules.system.router import health_router
from verve.modules.system.router import router as system_router
from verve.modules.system.service import (
    DATABASE_TIMEOUT_SECONDS,
    UNREACHABLE,
    EngineDatabase,
    refuse_unsafe_role,
)
from verve.modules.time.router import holidays_router
from verve.modules.time.router import router as attendance_router
from verve.ops.migrations import head_revision

API_PREFIX: Final = "/api/v1"
HEALTH_PREFIX: Final = "/health"
# The web app reaches the API through its own proxy route, so the client calls relative paths.
CLIENT_SERVER_URL: Final = "/api/proxy"
EPHEMERAL_SECRET_BYTES: Final = 48
API_ROUTERS: Final = (
    system_router,
    auth_router,
    admin_router,
    jobs_admin_router,
    people_router,
    org_router,
    audit_router,
    dashboard_router,
    attendance_router,
    holidays_router,
    leave_router,
    availability_router,
    approvals_router,
    notifications_router,
    salary_structures_router,
    payroll_router,
    bank_changes_router,
    grades_router,
    performance_router,
    announcements_router,
    recruiting_router,
    resume_router,
    screening_router,
    fairness_router,
    careers_router,
    onboarding_router,
    hire_router,
    knowledge_router,
    policy_answers_router,
    ai_usage_router,
    analytics_router,
    copilot_router,
    tokens_router,
    mcp_api_router,
    guardrail_events_router,
    quality_router,
)
# The routes that take a file (multipart), so a larger body; every other route takes 1 MiB. A
# name counts once a route has it.
UPLOAD_ROUTES: Final = frozenset(
    {
        "add_application",
        "upload_resume",
        "apply_for_job",
        "create_document",
        "upload_document_version",
    }
)

# FastAPI's native telemetry, all of it off and never configured from the environment.
NATIVE_TELEMETRY_OFF: Final[TelemetryConfig] = {
    "tracing": False,
    "metrics": False,
    "logs": False,
    "auto_configure": False,
}

log = structlog.get_logger(__name__)


class VerveAPI(FastAPI):
    """FastAPI whose OpenAPI schema documents the problem details every error uses."""

    def openapi(self) -> dict[str, Any]:
        """Return the OpenAPI schema, with problem details described."""
        schema = super().openapi()
        document_problem_responses(schema)
        return schema


def create_app(  # noqa: PLR0913 - keyword-only, one per injectable part
    settings: Settings | None = None,
    *,
    clock: Clock | None = None,
    ids: IdFactory | None = None,
    gateway: Gateway | None = None,
    lease_clock: Clock | None = None,
    copilot: runs.Copilot | None = None,
    analytics_sessions: async_sessionmaker[AsyncSession] | None = None,
) -> FastAPI:
    """Create the API.

    Args:
        settings: The settings; read from the environment when omitted.
        clock: The clock; derived from the settings when omitted.
        ids: The id factory; derived from the settings and the clock when omitted.
        gateway: The AI gateway, which stays the caller's to close; when omitted, the lifespan
            builds one from the settings and closes it.
        lease_clock: Real time for the assistant's run leases; the system clock when omitted.
            Leases never read the business clock, which a frozen profile stops.
        copilot: The assistant, which stays the caller's to start and stop; when omitted, the
            lifespan builds one (with a database configured), starts it and stops it.
        analytics_sessions: The session factory the analytics views are queried on, which
            stays the caller's; when omitted, the lifespan builds one on an engine without a
            pool (with a database configured) and disposes of it.

    Returns:
        The application, ready for uvicorn or a test client.
    """
    settings = settings if settings is not None else Settings()
    configure_logging(settings.app_profile)
    clock = clock if clock is not None else clock_from_settings(settings)
    app = VerveAPI(
        title="Verve API",
        version=__version__,
        lifespan=_lifespan,
        docs_url="/docs" if settings.docs_enabled else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.docs_enabled else None,
        generate_unique_id_function=_operation_id,
        telemetry=NATIVE_TELEMETRY_OFF,
    )
    app.state.settings = settings
    app.state.clock = clock
    app.state.injected_gateway = gateway
    app.state.gateway = gateway
    app.state.lease_clock = lease_clock if lease_clock is not None else SystemClock()
    app.state.injected_copilot = copilot
    app.state.copilot = copilot
    app.state.injected_analytics_sessions = analytics_sessions
    app.state.analytics_sessions = analytics_sessions
    app.state.ai_engine = None
    app.state.ai_sessions = None
    app.state.bulkhead = AiBulkhead(settings)
    app.state.ids = ids if ids is not None else ids_from_settings(settings, clock, "api")
    # Without JWT_SECRET (allowed in dev and test only) a random key signs this process's tokens.
    app.state.jwt_secret = settings.jwt_secret or SecretStr(
        secrets.token_urlsafe(EPHEMERAL_SECRET_BYTES)
    )
    app.state.password_hasher = PasswordHasher()
    # The approvals inbox reaches MCP execution through this, without importing the MCP server.
    app.state.mcp = McpExecutor(app.state)
    app.state.tracing = None
    app.state.metrics = None
    limits_clock = limiter_clock(settings.app_profile, clock)
    app.state.login_limiter = LoginLimiter.for_redis(RedisConnector(None), limits_clock)
    app.state.rate_limiter = RateLimiter.for_redis(RedisConnector(None), limits_clock)
    register_error_handlers(app)
    # Starlette runs the last-added middleware first: security headers wrap everything,
    # including the 500 response the request context middleware may send, and the body limit
    # runs inside both, so its 413 carries the request id and the headers too.
    app.add_middleware(
        BodyLimitMiddleware,
        default=DEFAULT_BODY_LIMIT,
        routes=upload_limits(),
        jsonrpc_paths=(MCP_PATH,),
    )
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(SecurityHeadersMiddleware, hsts=settings.hsts_enabled)
    if settings.metrics_enabled:
        _serve_metrics(app)
    app.include_router(health_router)
    app.include_router(mcp_router)
    for router in API_ROUTERS:
        app.include_router(router, prefix=API_PREFIX)
    return app


def _serve_metrics(app: FastAPI) -> None:
    """Serve `/metrics`, outside the API's prefix and the OpenAPI schema.

    Called only while metrics are on: with them off, no module under `verve.metrics.` is
    imported. The metrics middleware is added after the others, so that it runs first.
    """
    from verve.metrics.http import MetricsMiddleware  # noqa: PLC0415
    from verve.metrics.router import router as metrics_router  # noqa: PLC0415

    app.include_router(metrics_router)
    # Added after the others, so it runs first and times the responses they send too.
    app.add_middleware(MetricsMiddleware)


def upload_limits() -> dict[tuple[str, str], int]:
    """Return the method and full path of each upload route, with the body it may take."""
    return {
        (method, API_PREFIX + route.path): UPLOAD_BODY_LIMIT
        for router in API_ROUTERS
        for route in router.routes
        if isinstance(route, APIRoute) and route.name in UPLOAD_ROUTES
        for method in route.methods or ()
    }


def client_openapi(app: FastAPI) -> dict[str, Any]:
    """Return the OpenAPI schema the web client is generated from.

    The web app calls the API through its proxy at `/api/proxy`, so `/api/v1/*` paths lose their
    prefix, `/health/*` paths stay as they are, and nothing else is kept.

    Args:
        app: The API.

    Returns:
        A new schema; the app's own schema is left unchanged.
    """
    schema = copy.deepcopy(app.openapi())
    paths: dict[str, Any] = {}
    for path, item in schema["paths"].items():
        if path.startswith(f"{API_PREFIX}/"):
            paths[path.removeprefix(API_PREFIX)] = item
        elif path.startswith(f"{HEALTH_PREFIX}/"):
            paths[path] = item
    schema["paths"] = paths
    schema["servers"] = [{"url": CLIENT_SERVER_URL}]
    return schema


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:  # noqa: PLR0915 - each part in order
    settings: Settings = app.state.settings
    # Fail at startup, not at the first probe, if the image lacks the migration files.
    head = head_revision()
    # Likewise for an invalid payroll rules file: payroll never computes with unchecked rules.
    app.state.payroll_rules = load_payroll_rules(settings.payroll_rules_dir)
    plants = configure_planted(settings.verve_planted)
    if plants:
        log.warning("planted_active", plants=sorted(plants))
    announce_infra_faults(settings.infra_faults)
    engine = (
        make_engine(settings.database_url.get_secret_value()) if settings.database_url else None
    )
    app.state.engine = engine
    app.state.sessions = (
        make_session_factory(
            engine,
            clock=app.state.clock,
            ids=app.state.ids,
            statement_timeout_ms=settings.statement_timeout_ms,
            db_latency_ms=settings.infra_faults.db_latency_ms,
        )
        if engine
        else None
    )
    if engine is not None:
        try:
            await refuse_unsafe_role(EngineDatabase(engine))
        except Exception:
            await engine.dispose()
            raise
    ai_engine = _ai_sessions(app, settings)
    analytics_engine = _analytics_sessions(app, settings)
    redis_url = settings.redis_url.get_secret_value() if settings.redis_url else None
    app.state.redis = RedisConnector(redis_url, faults=settings.infra_faults)
    limits_clock = limiter_clock(settings.app_profile, app.state.clock)
    app.state.login_limiter = LoginLimiter.for_redis(app.state.redis, limits_clock)
    app.state.rate_limiter = RateLimiter.for_redis(app.state.redis, limits_clock)
    # Streams listen on a direct connection: a pooler in transaction mode would drop the LISTEN.
    direct_url = settings.database_url_direct or settings.database_url
    app.state.broker = broker_for(
        redis_url=redis_url, database_url=direct_url.get_secret_value() if direct_url else None
    )
    app.state.stream_lifetime = STREAM_LIFETIME
    # Before the gateway, so its model calls are traced; `None` without TRACE_DIR.
    tracing = configure_tracing(settings, "verve-api")
    app.state.tracing = tracing
    # Likewise; `None` while metrics are off.
    measured = configure_metrics(settings, "verve-api")
    app.state.metrics = measured
    injected: Gateway | None = app.state.injected_gateway
    gateway = injected or gateway_from_settings(
        settings, sessions=app.state.sessions, redis=app.state.redis
    )
    app.state.gateway = gateway
    copilot = _build_copilot(app, gateway)
    if copilot is not None:
        await _recover_runs(copilot)
        await copilot.supervisor.start()
    if settings.run_worker_in_process:
        log.warning(
            "run_worker_in_process_ignored",
            detail="RUN_WORKER_IN_PROCESS is not supported yet; run `verve worker` beside the API.",
        )
    if settings.jwt_secret is None:
        log.warning(
            "jwt_secret_ephemeral",
            detail="JWT_SECRET is not set: sessions end when the API restarts, and worker "
            "processes do not accept each other's tokens.",
        )
    log.info(
        "api_started",
        profile=settings.app_profile,
        clock_frozen=settings.clock_frozen,
        database_configured=engine is not None,
        redis_configured=redis_url is not None,
        migrations_head=head,
        payroll_rules=list(app.state.payroll_rules.years),
        llm_mode=settings.llm_mode,
        copilot=app.state.copilot is not None,
    )
    try:
        yield
    finally:
        # A copilot handed to `create_app` is its caller's to stop; ours stops before what it uses.
        if copilot is not None:
            await copilot.supervisor.stop()
            await copilot.aclose()
        # A gateway handed to `create_app` is its caller's to close.
        if injected is None:
            await gateway.aclose()
        await app.state.broker.aclose()
        await app.state.redis.aclose()
        await _dispose(analytics_engine, ai_engine, engine)
        # Last, so the spans and metrics of everything above are kept.
        if tracing is not None:
            tracing.shutdown()
        if measured is not None:
            measured.shutdown()
        reset_planted()


async def _dispose(*engines: AsyncEngine | None) -> None:
    """Close the pools of the engines that were built, in the order given."""
    for engine in engines:
        if engine is not None:
            await engine.dispose()


def _ai_sessions(app: FastAPI, settings: Settings) -> AsyncEngine | None:
    """Set the model-backed requests' session factory; return its engine, if one was built.

    With a database configured, the factory runs on the AI pool (`make_ai_engine`), with the
    main factory's clock, ids and statement timeout.
    """
    if settings.database_url is None:
        app.state.ai_engine = None
        app.state.ai_sessions = None
        return None
    engine = make_ai_engine(settings.database_url.get_secret_value(), settings)
    app.state.ai_engine = engine
    app.state.ai_sessions = make_session_factory(
        engine,
        clock=app.state.clock,
        ids=app.state.ids,
        statement_timeout_ms=settings.statement_timeout_ms,
    )
    return engine


def _analytics_sessions(app: FastAPI, settings: Settings) -> AsyncEngine | None:
    """Set the analytics session factory; return the engine built for it, if one was.

    A factory handed to `create_app` is kept, and stays its caller's. Otherwise, with a database
    configured, the factory runs on an engine without a pool: each question gets a connection of
    its own, closed when it ends.
    """
    injected: async_sessionmaker[AsyncSession] | None = app.state.injected_analytics_sessions
    if injected is not None or settings.database_url is None:
        app.state.analytics_sessions = injected
        return None
    engine = make_engine(settings.database_url.get_secret_value(), pooled=False)
    app.state.analytics_sessions = make_session_factory(
        engine,
        clock=app.state.clock,
        ids=app.state.ids,
        statement_timeout_ms=ANALYTICS_STATEMENT_TIMEOUT_MS,
    )
    return engine


def _build_copilot(app: FastAPI, gateway: Gateway) -> runs.Copilot | None:
    """Build the copilot this lifespan owns, or `None` when one was injected or there is no DB.

    An injected copilot is published on `app.state` as it is and left alone.
    """
    injected: runs.Copilot | None = app.state.injected_copilot
    if injected is not None or app.state.ai_sessions is None:
        app.state.copilot = injected
        return None
    copilot = runs.build_copilot(
        app.state.settings,
        sessions=app.state.ai_sessions,
        gateway=gateway,
        clock=app.state.clock,
        ids=app.state.ids,
        rules=app.state.payroll_rules,
        broker=app.state.broker,
        lease_clock=app.state.lease_clock,
        owner_id=runs.owner_id_for(socket.gethostname(), os.getpid()),
        analytics_sessions=app.state.analytics_sessions,
    )
    app.state.copilot = copilot
    return copilot


async def _recover_runs(copilot: runs.Copilot) -> None:
    """Mark the runs an earlier process left running as interrupted, before claiming any.

    A database that cannot be reached does not stop the API from starting: the supervisor's own
    recovery sweep finds those runs once it is reachable.
    """
    deps = copilot.deps
    try:
        async with asyncio.timeout(DATABASE_TIMEOUT_SECONDS):
            recovered = await runs.recover_expired(deps.sessions, deps.lease_clock)
    except (TimeoutError, SQLAlchemyError, OSError) as exc:
        log.warning("copilot_recovery_skipped", reason=UNREACHABLE, error=str(exc))
        return
    log.info("copilot_recovered", runs=recovered)


def _operation_id(route: APIRoute) -> str:
    # Route names are unique and read well in the generated client.
    return route.name
