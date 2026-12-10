"""The declarative base, the `Entity` columns and the flush hook that fills them.

Every domain table mixes in `Entity`: a UUIDv7 primary key, `created_at`, `updated_at` and a
`version` used for optimistic locking. The application, not the database, assigns ids and
timestamps: the session's flush hook takes them from the `IdFactory` and the `Clock` stored in
`session.info`, so a frozen clock gives reproducible rows.
"""

import uuid
from datetime import datetime
from typing import Any, Final

from sqlalchemy import DateTime, MetaData, text
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, declared_attr, mapped_column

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


class Entity:
    """Columns every domain table has.

    Attributes:
        id: UUIDv7 primary key from the `IdFactory`. The database's `uuidv7()` default only
            covers rows inserted outside the application.
        created_at: When the row was inserted, from the `Clock`.
        updated_at: When the row last changed, from the `Clock`.
        version: Optimistic-locking counter: an update of a stale row raises `StaleDataError`.
    """

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("uuidv7()"), sort_order=-1
    )
    created_at: Mapped[datetime] = mapped_column(sort_order=1)
    updated_at: Mapped[datetime] = mapped_column(sort_order=1)
    version: Mapped[int] = mapped_column(sort_order=1)

    @declared_attr.directive
    def __mapper_args__(cls) -> dict[str, Any]:  # noqa: N805
        """Let SQLAlchemy keep `version` and check it on every update."""
        return {"version_id_col": cls.version}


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
    for entity in session.new:
        if isinstance(entity, Entity):
            if _unset(entity, "id"):
                entity.id = ids.new()
            if _unset(entity, "created_at"):
                entity.created_at = clock.now()
            if _unset(entity, "updated_at"):
                entity.updated_at = entity.created_at
    for entity in session.dirty:
        if isinstance(entity, Entity) and session.is_modified(entity):
            entity.updated_at = clock.now()


def _unset(entity: Entity, attribute: str) -> bool:
    # Attributes of a new object read as None until something assigns them.
    return getattr(entity, attribute) is None
