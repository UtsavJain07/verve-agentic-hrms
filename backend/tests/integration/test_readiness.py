"""`/health/ready` against real servers: ready, degraded, not ready; and the startup role check."""

import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date

import psycopg
import pytest

from testkit import AppRunner, LogCapture, SettingsMaker
from testkit.databases import Database
from verve.core.clock import FrozenClock
from verve.core.db import libpq_url, make_engine
from verve.core.redis import RedisConnector
from verve.main import create_app
from verve.modules.system.schemas import ReadyStatus
from verve.modules.system.service import EngineDatabase, UnsafeDatabaseRoleError, check_readiness
from verve.ops.migrations import head_revision, known_revisions

UNREACHABLE_REDIS = "redis://127.0.0.1:1/0"
NO_WORKER = {
    "status": "degraded",
    "latency_ms": None,
    "detail": "no worker running",
    "last_heartbeat_at": None,
    "workers": 0,
}


@contextmanager
def worker_heartbeat(database: Database, age: str = "0 seconds") -> Iterator[None]:
    """Register a job worker whose last heartbeat is `age` old, as a running worker does."""
    with psycopg.connect(libpq_url(database.owner_url), autocommit=True) as conn:
        row = conn.execute(
            "INSERT INTO procrastinate.procrastinate_workers (last_heartbeat) "
            "VALUES (now() - %s::interval) RETURNING id",
            (age,),
        ).fetchone()
        assert row is not None
        try:
            yield
        finally:
            conn.execute("DELETE FROM procrastinate.procrastinate_workers WHERE id = %s", row)


def unreachable_database() -> str:
    # Nothing listens on port 1, so the connection is refused at once.
    return f"postgresql://verve_app:{secrets.token_hex(8)}@127.0.0.1:1/verve"


async def ready(
    make_settings: SettingsMaker, run_app: AppRunner, **values: str
) -> tuple[int, dict[str, object]]:
    async with run_app(create_app(make_settings(**values))) as client:
        response = await client.get("/health/ready")
    return response.status_code, response.json()


async def test_ready_with_the_app_role_and_redis(
    make_settings: SettingsMaker, run_app: AppRunner, database: Database, redis_url: str
) -> None:
    with worker_heartbeat(database):
        status, body = await ready(
            make_settings, run_app, database_url=database.app_url, redis_url=redis_url
        )

    assert status == 200
    assert body["status"] == "ready"
    checks = body["checks"]
    assert isinstance(checks, dict)
    assert checks["database"]["status"] == "ok"
    assert checks["migrations"] | {"latency_ms": None} == {
        "status": "ok",
        "latency_ms": None,
        "detail": None,
        "current": "0013",
        "head": "0013",
    }
    assert checks["redis"]["status"] == "ok"
    jobs = checks["jobs"]
    assert (jobs["status"], jobs["detail"], jobs["workers"]) == ("ok", None, 1)
    assert jobs["last_heartbeat_at"].endswith("Z")


async def test_ready_without_redis(
    make_settings: SettingsMaker, run_app: AppRunner, database: Database
) -> None:
    with worker_heartbeat(database):
        status, body = await ready(make_settings, run_app, database_url=database.app_url)

    assert (status, body["status"]) == (200, "ready")


async def test_degraded_when_redis_is_down(
    make_settings: SettingsMaker, run_app: AppRunner, database: Database
) -> None:
    with worker_heartbeat(database):
        status, body = await ready(
            make_settings, run_app, database_url=database.app_url, redis_url=UNREACHABLE_REDIS
        )

    assert (status, body["status"]) == (200, "degraded")


async def test_a_stopped_worker_only_degrades_readiness(
    make_settings: SettingsMaker, run_app: AppRunner, database: Database
) -> None:
    status, body = await ready(make_settings, run_app, database_url=database.app_url)

    assert (status, body["status"]) == (200, "degraded")
    checks = body["checks"]
    assert isinstance(checks, dict)
    assert checks["database"]["status"] == checks["migrations"]["status"] == "ok"
    assert checks["jobs"] | {"latency_ms": None} == NO_WORKER


async def test_a_silent_worker_is_reported_as_stale(
    make_settings: SettingsMaker, run_app: AppRunner, database: Database
) -> None:
    with worker_heartbeat(database, age="5 minutes"):
        status, body = await ready(make_settings, run_app, database_url=database.app_url)

    assert (status, body["status"]) == (200, "degraded")
    checks = body["checks"]
    assert isinstance(checks, dict)
    jobs = checks["jobs"]
    assert (jobs["status"], jobs["detail"], jobs["workers"]) == (
        "degraded",
        "worker heartbeat stale",
        0,
    )
    assert jobs["last_heartbeat_at"] is not None


async def test_not_ready_when_the_database_is_down(
    make_settings: SettingsMaker, run_app: AppRunner
) -> None:
    status, body = await ready(make_settings, run_app, database_url=unreachable_database())

    assert (status, body["status"]) == (503, "not_ready")
    checks = body["checks"]
    assert isinstance(checks, dict)
    assert checks["database"]["detail"] == "unreachable"
    assert checks["migrations"]["status"] == "unknown"
    assert (checks["jobs"]["status"], checks["jobs"]["detail"]) == (
        "unknown",
        "database unavailable",
    )


@pytest.mark.parametrize(
    ("role", "flag"), [("admin_url", "superuser"), ("owner_url", "owns_protected_tables")]
)
async def test_the_api_refuses_to_start_as_a_role_that_bypasses_row_level_security(
    make_settings: SettingsMaker,
    run_app: AppRunner,
    database: Database,
    logs: LogCapture,
    role: str,
    flag: str,
) -> None:
    app = create_app(make_settings(database_url=getattr(database, role)))
    logs.start()

    with pytest.raises(UnsafeDatabaseRoleError, match="bypasses row-level security"):
        async with run_app(app):
            pytest.fail("the API must not start")

    (event,) = logs.events("unsafe_database_role")
    assert event[flag] is True
    assert not logs.events("api_started")


async def test_readiness_still_reports_an_unsafe_role(database: Database) -> None:
    engine = make_engine(database.admin_url)
    try:
        report = await check_readiness(
            database=EngineDatabase(engine),
            redis=RedisConnector(None),
            clock=FrozenClock(date(2026, 10, 26)),
            head=head_revision(),
            known_revisions=known_revisions(),
        )
    finally:
        await engine.dispose()

    assert report.status is ReadyStatus.NOT_READY
    assert report.checks.database.detail == "unsafe role"
    assert report.checks.migrations.status == "ok"


async def test_not_ready_before_migrations(
    make_settings: SettingsMaker, run_app: AppRunner, fresh_database: Database
) -> None:
    status, body = await ready(make_settings, run_app, database_url=fresh_database.app_url)

    assert (status, body["status"]) == (503, "not_ready")
    checks = body["checks"]
    assert isinstance(checks, dict)
    assert checks["database"]["status"] == "ok"
    assert checks["migrations"]["status"] == "pending"
    assert checks["migrations"]["current"] is None
