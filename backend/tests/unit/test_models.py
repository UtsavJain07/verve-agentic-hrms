"""The `Entity` columns and the flush hook, checked without a database."""

import random
import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import DateTime, MetaData, inspect
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import DeclarativeBase, Mapped, make_transient_to_detached, mapped_column
from sqlalchemy.schema import CreateTable

from verve.core.clock import FrozenClock, unix_ms
from verve.core.db import AppSession
from verve.core.ids import IdFactory
from verve.core.models import NAMING_CONVENTION, Base, Entity, stamp_entities

START = datetime(2026, 10, 26, 4, 30, tzinfo=UTC)


class ProbeBase(DeclarativeBase):
    """A base of its own, so these tables never join the application's metadata."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    type_annotation_map = {datetime: DateTime(timezone=True)}  # noqa: RUF012


class Widget(Entity, ProbeBase):
    __tablename__ = "widget"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    name: Mapped[str]


class Note(ProbeBase):
    """A mapped class without the `Entity` columns."""

    __tablename__ = "note"

    id: Mapped[int] = mapped_column(primary_key=True)
    text: Mapped[str]


@pytest.fixture
def clock() -> FrozenClock:
    return FrozenClock(date(2026, 10, 26))


@pytest.fixture
def session(clock: FrozenClock) -> AppSession:
    return AppSession(info={"clock": clock, "ids": IdFactory(clock, random.Random(1), "test")})


def persisted(session: AppSession, widget: Widget) -> Widget:
    # Attach the widget as if it had been loaded from the database.
    make_transient_to_detached(widget)
    session.add(widget)
    return widget


def test_entity_tables_put_the_id_first_and_bookkeeping_last() -> None:
    columns = [column.name for column in Widget.__table__.columns]

    assert columns == ["id", "name", "created_at", "updated_at", "version"]


def test_entity_columns_in_postgresql() -> None:
    ddl = str(CreateTable(Widget.__table__).compile(dialect=postgresql.dialect()))

    assert "id UUID DEFAULT uuidv7() NOT NULL" in ddl
    assert "created_at TIMESTAMP WITH TIME ZONE NOT NULL" in ddl
    assert "version INTEGER NOT NULL" in ddl
    assert "CONSTRAINT pk_widget PRIMARY KEY (id)" in ddl


def test_version_is_the_optimistic_locking_column() -> None:
    assert inspect(Widget).version_id_col is Widget.__table__.c.version


def test_the_application_metadata_names_constraints() -> None:
    assert Base.metadata.naming_convention["pk"] == "pk_%(table_name)s"
    timestamp_type = Base.registry.type_annotation_map[datetime]
    assert isinstance(timestamp_type, DateTime)
    assert timestamp_type.timezone


def test_new_entities_get_an_id_and_timestamps(session: AppSession) -> None:
    widget = Widget(name="first")
    session.add(widget)

    stamp_entities(session, None, None)

    assert widget.id.version == 7
    assert widget.id.int >> 80 == unix_ms(START)
    assert widget.created_at == START + timedelta(milliseconds=1)
    assert widget.updated_at == widget.created_at


def test_values_set_on_new_entities_are_kept(session: AppSession) -> None:
    chosen_id = uuid.UUID(int=7)
    created = datetime(2026, 1, 1, tzinfo=UTC)
    widget = Widget(id=chosen_id, name="imported", created_at=created)
    session.add(widget)

    stamp_entities(session, None, None)

    assert widget.id == chosen_id
    assert widget.created_at == created
    assert widget.updated_at == created


def test_changed_entities_are_touched(session: AppSession, clock: FrozenClock) -> None:
    widget = persisted(
        session,
        Widget(id=uuid.UUID(int=1), name="old", created_at=START, updated_at=START, version=1),
    )
    clock.advance(timedelta(hours=1))

    widget.name = "new"
    stamp_entities(session, None, None)

    assert widget.updated_at == START + timedelta(hours=1)
    assert widget.created_at == START


def test_entities_set_to_the_same_value_are_not_touched(session: AppSession) -> None:
    widget = persisted(
        session,
        Widget(id=uuid.UUID(int=2), name="same", created_at=START, updated_at=START, version=1),
    )

    widget.name = "same"
    stamp_entities(session, None, None)

    assert widget.updated_at == START


def test_other_mapped_objects_are_left_alone(session: AppSession) -> None:
    note = Note(id=1, text="hello")
    session.add(note)

    stamp_entities(session, None, None)

    assert inspect(note).attrs.text.value == "hello"
    assert not hasattr(note, "created_at")
