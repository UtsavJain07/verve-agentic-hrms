"""The application factory, its lifespan and the client schema."""

import random
import secrets
from datetime import date

import httpx
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncEngine

from testkit import AppRunner, LogCapture, SettingsMaker
from verve.core.clock import FrozenClock
from verve.core.config import AppProfile
from verve.core.ids import IdFactory
from verve.main import client_openapi, create_app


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
    make_settings: SettingsMaker, run_app: AppRunner, logs: LogCapture
) -> None:
    # Nothing listens on port 1: the startup role check gives up, and readiness reports it.
    settings = make_settings(
        database_url=f"postgresql://verve_app:{secrets.token_hex(8)}@127.0.0.1:1/verve",
        redis_url="redis://127.0.0.1:1/0",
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
    assert started["migrations_head"] == "0005"
    assert started["clock_frozen"] is False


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
        assert app.state.redis.client is None

    (started,) = logs.events("api_started")
    assert started["database_configured"] is False
    assert started["profile"] == "test"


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
