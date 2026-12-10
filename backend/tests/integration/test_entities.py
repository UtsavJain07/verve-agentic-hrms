"""Entities in a real database: stamping, optimistic locking and the `uuidv7()` fallback."""

import random
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi import FastAPI
from sqlalchemy import DateTime, MetaData, func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase, Mapped
from sqlalchemy.orm.exc import StaleDataError

from testkit import AppRunner, SettingsMaker, bearer
from testkit.databases import Database
from verve.core.clock import FrozenClock, unix_ms
from verve.core.db import SessionDep, make_engine, make_session_factory
from verve.core.errors import Conflict
from verve.core.ids import IdFactory
from verve.core.models import NAMING_CONVENTION, Entity
from verve.core.security import Principal, Role
from verve.main import create_app

START = datetime(2026, 10, 26, 4, 30, tzinfo=UTC)


class ProbeBase(DeclarativeBase):
    """A base of its own, so the probe table never joins the application's metadata."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    type_annotation_map = {datetime: DateTime(timezone=True)}  # noqa: RUF012


class Gadget(Entity, ProbeBase):
    __tablename__ = "entity_probe"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    name: Mapped[str]


@pytest.fixture
async def owner_engine(database: Database) -> AsyncIterator[AsyncEngine]:
    engine = make_engine(database.owner_url)
    yield engine
    await engine.dispose()


@pytest.fixture
async def app_engine(database: Database) -> AsyncIterator[AsyncEngine]:
    engine = make_engine(database.app_url)
    yield engine
    await engine.dispose()


@pytest.fixture
async def probe_table(owner_engine: AsyncEngine) -> AsyncIterator[None]:
    # The owner creates the table, as a migration would; default privileges let the app use it.
    async with owner_engine.begin() as conn:
        await conn.run_sync(ProbeBase.metadata.create_all)
    yield
    async with owner_engine.begin() as conn:
        await conn.run_sync(ProbeBase.metadata.drop_all)


@pytest.fixture
def clock() -> FrozenClock:
    return FrozenClock(date(2026, 10, 26))


@pytest.fixture
def sessions(app_engine: AsyncEngine, clock: FrozenClock) -> async_sessionmaker[AsyncSession]:
    return make_session_factory(
        app_engine, clock=clock, ids=IdFactory(clock, random.Random(7), "test")
    )


async def add_gadget(sessions: async_sessionmaker[AsyncSession], name: str) -> Gadget:
    async with sessions() as session, session.begin():
        gadget = Gadget(name=name)
        session.add(gadget)
    return gadget


@pytest.mark.usefixtures("probe_table")
async def test_inserts_get_ids_timestamps_and_a_version(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    gadget = await add_gadget(sessions, "first")

    async with sessions() as session:
        stored = await session.get(Gadget, gadget.id)

    assert stored is not None
    assert stored.id.version == 7
    assert stored.id.int >> 80 == unix_ms(START)
    assert stored.created_at == START + timedelta(milliseconds=1)
    assert stored.updated_at == stored.created_at
    assert stored.version == 1


@pytest.mark.usefixtures("probe_table")
async def test_updates_touch_the_row_and_bump_the_version(
    sessions: async_sessionmaker[AsyncSession], clock: FrozenClock
) -> None:
    gadget = await add_gadget(sessions, "before")
    clock.advance(timedelta(hours=2))

    async with sessions() as session, session.begin():
        stored = await session.get(Gadget, gadget.id)
        assert stored is not None
        stored.name = "after"

    assert stored.version == 2
    assert stored.updated_at - stored.created_at > timedelta(hours=2)


@pytest.mark.usefixtures("probe_table")
async def test_a_stale_update_is_refused(sessions: async_sessionmaker[AsyncSession]) -> None:
    gadget = await add_gadget(sessions, "shared")

    async with sessions() as first, sessions() as second:
        mine = await first.get(Gadget, gadget.id)
        theirs = await second.get(Gadget, gadget.id)
        assert mine is not None
        assert theirs is not None
        mine.name = "mine"
        await first.commit()
        theirs.name = "theirs"
        with pytest.raises(StaleDataError):
            await second.commit()


@pytest.mark.usefixtures("probe_table")
async def test_rows_written_outside_the_application_get_a_uuidv7(app_engine: AsyncEngine) -> None:
    async with app_engine.begin() as conn:
        new_id = await conn.scalar(
            text(
                "INSERT INTO app.entity_probe (name, created_at, updated_at, version) "
                "VALUES ('imported', :at, :at, 1) RETURNING id"
            ),
            {"at": START},
        )

    assert isinstance(new_id, uuid.UUID)
    assert new_id.version == 7


@pytest.mark.usefixtures("probe_table")
async def test_route_sessions_commit_on_success_and_roll_back_on_errors(
    make_settings: SettingsMaker, run_app: AppRunner, database: Database, app_engine: AsyncEngine
) -> None:
    app: FastAPI = create_app(make_settings(database_url=database.app_url))

    @app.post("/gadgets")
    async def create_gadget(session: SessionDep) -> dict[str, str]:
        gadget = Gadget(name="kept")
        session.add(gadget)
        await session.flush()
        return {"id": str(gadget.id)}

    @app.post("/gadgets/conflict")
    async def create_then_fail(session: SessionDep) -> None:
        session.add(Gadget(name="rolled back"))
        await session.flush()
        raise Conflict("Something changed meanwhile.")

    headers = bearer(app, Principal(user_id=uuid.uuid4(), employee_id=None, role=Role.EMPLOYEE))
    async with run_app(app) as client:
        created = await client.post("/gadgets", headers=headers)
        failed = await client.post("/gadgets/conflict", headers=headers)

    async with app_engine.connect() as conn:
        names = (await conn.scalars(select(Gadget.name).order_by(func.lower(Gadget.name)))).all()

    assert created.status_code == 200
    assert uuid.UUID(created.json()["id"]).version == 7
    assert failed.status_code == 409
    assert names == ["kept"]
