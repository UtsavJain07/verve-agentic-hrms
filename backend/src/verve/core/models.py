"""The declarative base, the `Entity` columns and the flush hook that fills them.

Every domain table mixes in `Entity`: a UUIDv7 primary key, `created_at`, `updated_at` and a
`version` used for optimistic locking. Tables keyed by something else (such as a private record
keyed by its employee) mix in `Versioned`, which has the same columns without the `id`. The
application, not the database, assigns ids and timestamps: the session's flush hook takes them
from the `IdFactory` and the `Clock` stored in `session.info`, so a frozen clock gives
reproducible rows.
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any, Final

from sqlalchemy import DateTime, Dialect, MetaData, Text, text
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, declared_attr, mapped_column
from sqlalchemy.types import TypeDecorator

from verve.core.clock import Clock
from verve.core.ids import IdFactory

# Stable constraint names, so later migrations can refer to them.
NAMING_CONVENTION: Final = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """Base class of every mapped table. Datetimes are always `timestamptz`."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    type_annotation_map = {datetime: DateTime(timezone=True)}  # noqa: RUF012


class TextEnum[EnumT: StrEnum](TypeDecorator[EnumT]):
    """A `StrEnum` stored as its text value; the table's CHECK constraint lists the values.

    Args:
        enum_type: The enum class the column holds.
    """

    impl = Text
    cache_ok = True

    def __init__(self, enum_type: type[EnumT]) -> None:
        super().__init__()
        # The attribute is named after the argument, so SQLAlchemy can build a cache key from it.
        self.enum_type = enum_type

    def process_bind_param(self, value: EnumT | None, dialect: Dialect) -> str | None:  # noqa: ARG002
        """Store the enum's text value."""
        return None if value is None else self.enum_type(value).value

    def process_result_value(self, value: Any | None, dialect: Dialect) -> EnumT | None:  # noqa: ARG002
        """Read the text value back as the enum."""
        return None if value is None else self.enum_type(value)


class Versioned:
    """Bookkeeping columns: when a row was written, and a counter for optimistic locking.

    Attributes:
        created_at: When the row was inserted, from the `Clock`.
        updated_at: When the row last changed, from the `Clock`.
        version: Optimistic-locking counter: an update of a stale row raises `StaleDataError`.
    """

    created_at: Mapped[datetime] = mapped_column(sort_order=1)
    updated_at: Mapped[datetime] = mapped_column(sort_order=1)
    version: Mapped[int] = mapped_column(sort_order=1)

    @declared_attr.directive
    def __mapper_args__(cls) -> dict[str, Any]:  # noqa: N805
        """Let SQLAlchemy keep `version` and check it on every update."""
        return {"version_id_col": cls.version}


class Entity(Versioned):
    """Columns every domain table has: a UUIDv7 `id` and the `Versioned` bookkeeping.

    Attributes:
        id: UUIDv7 primary key from the `IdFactory`. The database's `uuidv7()` default only
            covers rows inserted outside the application.
    """

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("uuidv7()"), sort_order=-1
    )


def stamp_entities(session: Session, _flush_context: object, _instances: object) -> None:
    """`before_flush` hook: give new entities an id and timestamps, and touch changed ones.

    Values a caller set explicitly on a new entity are kept.

    Args:
        session: The session being flushed. Its `info` holds the `clock` and the `ids` factory.
        _flush_context: Unused, part of the event's signature.
        _instances: Unused, part of the event's signature.
    """
    clock: Clock = session.info["clock"]
    ids: IdFactory = session.info["ids"]
    for row in session.new:
        if isinstance(row, Entity) and _unset(row, "id"):
            row.id = ids.new()
        if isinstance(row, Versioned):
            if _unset(row, "created_at"):
                row.created_at = clock.now()
            if _unset(row, "updated_at"):
                row.updated_at = row.created_at
    for row in session.dirty:
        if isinstance(row, Versioned) and session.is_modified(row):
            row.updated_at = clock.now()


def _unset(row: Versioned, attribute: str) -> bool:
    # Attributes of a new object read as None until something assigns them.
    return getattr(row, attribute) is None
