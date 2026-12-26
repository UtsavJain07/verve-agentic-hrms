"""Database URLs, engines and sessions, without a database."""

import random
import secrets
from datetime import date

import pytest
from fastapi import FastAPI
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool

from testkit import AppRunner
from verve.core.clock import FrozenClock
from verve.core.config import STATEMENT_TIMEOUT_MS
from verve.core.db import (
    MAX_OVERFLOW,
    POOL_SIZE,
    AnalyticsSessionsDep,
    AppSession,
    EngineDep,
    SessionDep,
    libpq_url,
    make_engine,
    make_session_factory,
    sqlalchemy_url,
    url_with_credentials,
)
from verve.core.ids import IdFactory


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://verve@db.example.com/verve",
        "postgres://verve@db.example.com/verve",
        "postgresql+psycopg://verve@db.example.com/verve",
    ],
)
def test_urls_convert_between_sqlalchemy_and_libpq_forms(url: str) -> None:
    assert sqlalchemy_url(url) == "postgresql+psycopg://verve@db.example.com/verve"
    assert libpq_url(url) == "postgresql://verve@db.example.com/verve"


def test_other_urls_are_refused_without_echoing_them() -> None:
    password = secrets.token_hex(8)

    with pytest.raises(ValueError, match="Unsupported database URL") as excinfo:
        sqlalchemy_url(f"mysql://verve:{password}@db.example.com/verve")

    assert password not in str(excinfo.value)


def test_url_with_credentials_swaps_the_role() -> None:
    password = secrets.token_hex(8) + "@/:?#%"

    url = url_with_credentials(
        "postgresql://admin:x@db.example.com:5432/verve", "verve_app", password
    )

    parsed = make_url(url)
    assert (parsed.username, parsed.password) == ("verve_app", password)
    assert (parsed.host, parsed.port, parsed.database) == ("db.example.com", 5432, "verve")


async def test_engines_use_psycopg_with_a_small_pre_pinged_pool() -> None:
    # Nothing listens on port 1; creating an engine never connects.
    engine = make_engine(f"postgres://verve_app:{secrets.token_hex(8)}@127.0.0.1:1/verve")
    try:
        assert engine.url.drivername == "postgresql+psycopg"
        assert engine.pool.size() == POOL_SIZE
        assert engine.pool._max_overflow == MAX_OVERFLOW
        assert engine.pool._pre_ping
    finally:
        await engine.dispose()


async def test_an_unpooled_engine_opens_a_connection_per_use() -> None:
    engine = make_engine(
        f"postgresql://verve_app:{secrets.token_hex(8)}@127.0.0.1:1/verve", pooled=False
    )
    try:
        assert engine.url.drivername == "postgresql+psycopg"
        assert isinstance(engine.pool, NullPool)
    finally:
        await engine.dispose()


async def test_sessions_carry_the_clock_and_the_id_factory() -> None:
    engine = make_engine(f"postgresql://verve_app:{secrets.token_hex(8)}@127.0.0.1:1/verve")
    clock = FrozenClock(date(2026, 10, 26))
    ids = IdFactory(clock, random.Random(1), "test")
    try:
        sessions = make_session_factory(engine, clock=clock, ids=ids)
        async with sessions() as session:
            assert session.info == {
                "clock": clock,
                "ids": ids,
                "statement_timeout_ms": STATEMENT_TIMEOUT_MS,
            }
            assert isinstance(session.sync_session, AppSession)
        assert sessions.kw["expire_on_commit"] is False
        slow = make_session_factory(engine, clock=clock, ids=ids, statement_timeout_ms=60_000)
        async with slow() as session:
            assert session.info["statement_timeout_ms"] == 60_000
    finally:
        await engine.dispose()


async def test_routes_needing_a_session_fail_without_a_database(
    app: FastAPI, run_app: AppRunner
) -> None:
    @app.get("/needs-session")
    async def needs_session(_session: SessionDep) -> None:
        return None

    @app.get("/engine")
    async def engine(engine: EngineDep) -> dict[str, bool]:
        return {"configured": engine is not None}

    async with run_app(app) as client:
        session_response = await client.get("/needs-session")
        engine_response = await client.get("/engine")

    assert session_response.status_code == 503
    assert session_response.json()["detail"] == "The database is not configured."
    assert engine_response.json() == {"configured": False}


async def test_analytics_routes_fail_without_a_database_too(
    app: FastAPI, run_app: AppRunner
) -> None:
    @app.get("/needs-analytics")
    async def needs_analytics(_sessions: AnalyticsSessionsDep) -> None:
        return None

    async with run_app(app) as client:
        response = await client.get("/needs-analytics")

    assert response.status_code == 503
    assert response.json()["detail"] == "The database is not configured."
