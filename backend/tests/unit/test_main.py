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


async def test_the_lifespan_builds_and_releases_connections_lazily(
    make_settings: SettingsMaker, run_app: AppRunner, logs: LogCapture
) -> None:
    # Nothing listens on port 1: the lifespan must not try to connect.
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

    (started,) = logs.events("api_started")
    assert started["database_configured"] is True
    assert started["redis_configured"] is True
    assert started["migrations_head"] == "0001"
    assert started["clock_frozen"] is False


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

    assert set(schema["paths"]) == {"/meta", "/health/live", "/health/ready"}
    assert schema["servers"] == [{"url": "/api/proxy"}]
    assert "/api/v1/meta" in app.openapi()["paths"]
    assert "servers" not in app.openapi()


def test_operation_ids_are_route_names(app: FastAPI) -> None:
    paths = app.openapi()["paths"]

    assert paths["/api/v1/meta"]["get"]["operationId"] == "get_meta"
    assert paths["/health/ready"]["get"]["operationId"] == "health_ready"
