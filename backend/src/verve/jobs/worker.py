"""`verve worker`: the job queue's worker and the outbox relay, in one process.

The worker runs consumer and periodic jobs; procrastinate records its heartbeat every few
seconds, which the API's readiness check reads. The relay runs beside it in the same event loop.
Jobs reach the AI models through one gateway, built from the worker's settings, after the
worker's tracing (`TRACE_DIR`) and metrics (`METRICS_ENABLED`, served on `WORKER_METRICS_PORT`)
are configured. On SIGINT or SIGTERM the worker finishes the jobs it is running, then the relay
stops, the gateway closes, and tracing and metrics shut down last. Planted regressions
(`VERVE_PLANTED`, dev and test only) are logged loudly at startup.

Like the API, the worker refuses to start with an invalid payroll rules file, and under a
database role that bypasses row-level security, for each URL it uses. Unlike the API, it also
refuses to start while the database is unreachable: it has nothing to do without one, and its
supervisor starts it again.
"""

import asyncio
import contextlib
from typing import Final

import structlog
from sqlalchemy.exc import SQLAlchemyError

from verve.ai.llm import gateway_from_settings
from verve.ai.tracing import configure_tracing
from verve.core.broker import broker_for
from verve.core.clock import clock_from_settings
from verve.core.config import WorkerSettings
from verve.core.db import make_engine, make_session_factory
from verve.core.ids import ids_from_settings
from verve.core.infra_faults import announce_infra_faults
from verve.core.payroll_rules import load_payroll_rules
from verve.core.planted import configure_planted, reset_planted
from verve.core.redis import RedisConnector
from verve.jobs.app import make_job_app
from verve.jobs.deps import DEPS_KEY, JobDeps
from verve.jobs.relay import Relay
from verve.metrics import configure_metrics
from verve.modules.payroll.rules import RulesBook, RulesError
from verve.modules.system.service import DATABASE_TIMEOUT_SECONDS, EngineDatabase, RoleFlags

WORKER_NAME: Final = "verve-worker"
# The queue needs a connection per running job, one to listen and one to spare.
EXTRA_CONNECTIONS: Final = 2

log = structlog.get_logger(__name__)


class WorkerStartupError(RuntimeError):
    """The worker must not start: invalid payroll rules, or an unsafe or unreachable database."""


async def run_worker(settings: WorkerSettings) -> None:
    """Run the worker and the relay until the process is asked to stop.

    Args:
        settings: The worker's settings.

    Raises:
        WorkerStartupError: If a payroll rules file is invalid, a database role is unsafe or the
            database cannot be reached; nothing has started by then.
    """
    payroll_rules = load_rules(settings)
    await refuse_unsafe_roles(settings)
    plants = configure_planted(settings.verve_planted)
    if plants:
        log.warning("planted_active", plants=sorted(plants))
    announce_infra_faults(settings.infra_faults)
    clock = clock_from_settings(settings)
    engine = make_engine(settings.database_url.get_secret_value())
    sessions = make_session_factory(
        engine,
        clock=clock,
        ids=ids_from_settings(settings, clock, "worker"),
        statement_timeout_ms=settings.statement_timeout_ms,
        db_latency_ms=settings.infra_faults.db_latency_ms,
    )
    redis_url = settings.redis_url.get_secret_value() if settings.redis_url else None
    broker = broker_for(redis_url=redis_url, database_url=settings.direct_url)
    redis = RedisConnector(redis_url, faults=settings.infra_faults)
    # Before the gateway, so its model calls are traced; `None` without TRACE_DIR.
    tracing = configure_tracing(settings, "verve-worker")
    # Likewise; `None` while metrics are off.
    measured = configure_metrics(settings, "verve-worker")
    if settings.metrics_enabled:
        # Imported only when on: with metrics off no module under `verve.metrics.` is loaded.
        from verve.metrics import worker as metrics_worker  # noqa: PLC0415

        metrics_worker.start(settings)
    gateway = gateway_from_settings(settings, sessions=sessions, redis=redis)
    job_app = make_job_app(
        settings.direct_url,
        max_size=settings.worker_concurrency + EXTRA_CONNECTIONS,
        # Business time frozen at an anchor date must not meet real dates: periodic jobs act on
        # the time they were scheduled for (exits, reminders, accruals), so a frozen worker
        # defers none of them.
        scheduled=not settings.clock_frozen,
    )
    stop = asyncio.Event()
    log.info(
        "worker_started",
        concurrency=settings.worker_concurrency,
        clock_frozen=settings.clock_frozen,
        realtime="redis" if redis_url else "postgres",
        llm_mode=settings.llm_mode,
    )
    try:
        async with job_app.open_async():
            relay = Relay(sessions, job_app, listen_url=settings.direct_url)
            relay_task = asyncio.create_task(relay.run(stop))
            try:
                await job_app.run_worker_async(
                    name=WORKER_NAME,
                    concurrency=settings.worker_concurrency,
                    additional_context={
                        DEPS_KEY: JobDeps(
                            sessions,
                            broker,
                            clock,
                            payroll_rules,
                            gateway,
                            thread_retention=settings.agent_thread_retention,
                            guard_flag_threshold=settings.guard_flag_threshold,
                        )
                    },
                    install_signal_handlers=True,
                )
            finally:
                stop.set()
                with contextlib.suppress(asyncio.CancelledError):
                    await relay_task
    finally:
        # The gateway may still write its usage log through the engine, so it closes first.
        await gateway.aclose()
        await redis.aclose()
        await broker.aclose()
        await engine.dispose()
        # Last, so the spans and metrics of everything above are kept.
        if tracing is not None:
            tracing.shutdown()
        if measured is not None:
            measured.shutdown()
        reset_planted()
        log.info("worker_stopped")


def load_rules(settings: WorkerSettings) -> RulesBook:
    """Startup check: load the payroll rules, or raise with the reason a file is invalid.

    Raises:
        WorkerStartupError: If a rules file is invalid.
    """
    try:
        return load_payroll_rules(settings.payroll_rules_dir)
    except RulesError as exc:
        raise WorkerStartupError(str(exc)) from exc


async def refuse_unsafe_roles(settings: WorkerSettings) -> None:
    """Startup check: raise unless each database URL of the worker connects as a safe role.

    The direct URL, which the job queue and the relay use, is checked too when it differs. The
    log names the setting and the role's privileges, never a URL.

    Args:
        settings: The worker's settings.

    Raises:
        WorkerStartupError: If a role is a superuser, has BYPASSRLS or owns a protected table,
            or if its database cannot be reached in time.
    """
    for setting, url in _database_urls(settings):
        flags = await _role_flags(setting, url)
        if flags.unsafe:
            log.critical("worker_refused_unsafe_role", setting=setting, **flags.log_fields())
            raise WorkerStartupError(
                f"{setting} connects as the role {flags.role_name!r}, which bypasses row-level "
                "security: use a role that is not a superuser, has NOBYPASSRLS and owns no "
                "protected table."
            )


def _database_urls(settings: WorkerSettings) -> list[tuple[str, str]]:
    """Return each database URL the worker uses, with the name of its setting."""
    urls = [("DATABASE_URL", settings.database_url.get_secret_value())]
    if settings.direct_url != urls[0][1]:
        urls.append(("DATABASE_URL_DIRECT", settings.direct_url))
    return urls


async def _role_flags(setting: str, url: str) -> RoleFlags:
    """Read the privileges of the role `url` connects as, on an engine of its own."""
    engine = make_engine(url)
    try:
        async with asyncio.timeout(DATABASE_TIMEOUT_SECONDS):
            return await EngineDatabase(engine).role_flags()
    except (TimeoutError, SQLAlchemyError, OSError) as exc:
        # Only the kind of failure, without a traceback: a driver's message may carry the
        # server's address.
        log.error(  # noqa: TRY400
            "worker_database_unreachable", setting=setting, error=type(exc).__name__
        )
        raise WorkerStartupError(f"The database of {setting} cannot be reached.") from exc
    finally:
        await engine.dispose()
