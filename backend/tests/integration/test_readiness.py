"""`/health/ready` against real servers: ready, degraded, not ready."""

import secrets

from testkit import AppRunner, SettingsMaker
from testkit.databases import Database
from verve.main import create_app

UNREACHABLE_REDIS = "redis://127.0.0.1:1/0"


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
        "current": "0001",
        "head": "0001",
    }
    assert checks["redis"]["status"] == "ok"


async def test_ready_without_redis(
    make_settings: SettingsMaker, run_app: AppRunner, database: Database
) -> None:
    status, body = await ready(make_settings, run_app, database_url=database.app_url)

    assert (status, body["status"]) == (200, "ready")


async def test_degraded_when_redis_is_down(
    make_settings: SettingsMaker, run_app: AppRunner, database: Database
) -> None:
    status, body = await ready(
        make_settings, run_app, database_url=database.app_url, redis_url=UNREACHABLE_REDIS
    )

    assert (status, body["status"]) == (200, "degraded")


async def test_not_ready_when_the_database_is_down(
    make_settings: SettingsMaker, run_app: AppRunner
) -> None:
    status, body = await ready(make_settings, run_app, database_url=unreachable_database())

    assert (status, body["status"]) == (503, "not_ready")
    checks = body["checks"]
    assert isinstance(checks, dict)
    assert checks["database"]["detail"] == "unreachable"
    assert checks["migrations"]["status"] == "unknown"


async def test_not_ready_as_a_superuser(
    make_settings: SettingsMaker, run_app: AppRunner, database: Database
) -> None:
    status, body = await ready(make_settings, run_app, database_url=database.admin_url)

    assert (status, body["status"]) == (503, "not_ready")
    checks = body["checks"]
    assert isinstance(checks, dict)
    assert checks["database"]["detail"] == "unsafe role"
    assert checks["migrations"]["status"] == "ok"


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
