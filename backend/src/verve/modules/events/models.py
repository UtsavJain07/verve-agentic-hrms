"""The outbox table and the event topics (migration 0006)."""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from verve.core.models import Base, TextEnum


class Topic(StrEnum):
    """What happened. A topic is also the kind of the notifications and emails it leads to."""

    LEAVE_REQUESTED = "leave.requested"
    LEAVE_DECIDED = "leave.decided"
    LEAVE_CANCELLED = "leave.cancelled"
    LEAVE_WITHDRAWN = "leave.withdrawn"
    REGULARISATION_REQUESTED = "regularisation.requested"
    REGULARISATION_DECIDED = "regularisation.decided"
    APPROVAL_REMINDER = "approval.reminder"
    EMPLOYEE_EXITED = "employee.exited"


class DomainEvent(Base):
    """One event in the outbox, written in the same transaction as the change it describes.

    Attributes:
        id: UUIDv7, so ids sort in the order events were written.
        topic: What happened.
        aggregate_type: The kind of record it happened to, such as `leave_request`.
        aggregate_id: That record's id.
        payload: What the consumers need to know, as JSON.
        occurred_at: When it happened, from the application clock.
        published_at: When the relay handed it to its consumers; `None` until then.
        attempts: How many times the relay tried to hand it over.
        last_error: Why the last attempt failed, if it did.
    """

    __tablename__ = "domain_events"
    # Only the system reads the outbox, so an insert cannot return the new row.
    __table_args__ = {"schema": "app", "implicit_returning": False}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=text("uuidv7()"))
    topic: Mapped[Topic] = mapped_column(TextEnum(Topic))
    aggregate_type: Mapped[str]
    aggregate_id: Mapped[uuid.UUID]
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    occurred_at: Mapped[datetime]
    published_at: Mapped[datetime | None]
    attempts: Mapped[int] = mapped_column(server_default=text("0"))
    last_error: Mapped[str | None]
