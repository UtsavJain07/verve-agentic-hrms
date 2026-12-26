"""The row class of pinned analytics answers (migration 0035)."""

import uuid
from typing import Any

from sqlalchemy import CHAR, ForeignKey
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from verve.core.models import Base, Entity


class AnalyticsPinRow(Entity, Base):
    """An answer a person pinned to the Command Center, run again whenever it is shown.

    Only its owner (and the system) reads, changes or removes it. A person pins a statement once.

    Attributes:
        user_id: Who pinned it.
        question: The question it answers.
        sql: The validated statement, as it ran when pinned.
        sql_sha256: The statement's SHA-256, in hex: one pin per person and statement.
        chart: The checked chart, as JSON.
        title: Its title, at most 80 characters.
        query_id: The question it was pinned from (no foreign key: questions are pruned).
    """

    __tablename__ = "analytics_pins"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.users.id"))
    question: Mapped[str]
    sql: Mapped[str]
    sql_sha256: Mapped[str] = mapped_column(CHAR(64))
    chart: Mapped[dict[str, Any]] = mapped_column(JSONB)
    title: Mapped[str]
    query_id: Mapped[uuid.UUID | None]
