"""Tables of the notifications module (migration 0006)."""

import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, Text, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from verve.core.models import Base, TextEnum, Versioned
from verve.modules.events.models import Topic


class Notification(Base):
    """A message in a user's in-app inbox.

    Attributes:
        id: UUIDv7, so ids sort newest last.
        user_id: Who it is for.
        kind: The topic of the event behind it.
        title: One line, shown in the list.
        body: More detail.
        link: Where in the app it leads, if anywhere.
        event_id: The outbox event it came from; unique per user, so a repeated delivery adds
            nothing. `None` for notifications written by the seed.
        read_at: When the user marked it read.
        created_at: When it was written.
    """

    __tablename__ = "notifications"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=text("uuidv7()"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.users.id"))
    kind: Mapped[Topic] = mapped_column(TextEnum(Topic))
    title: Mapped[str]
    body: Mapped[str]
    link: Mapped[str | None]
    event_id: Mapped[uuid.UUID | None]
    read_at: Mapped[datetime | None]
    created_at: Mapped[datetime]


class NotificationPreference(Versioned, Base):
    """Which kinds of notification a user also receives by (mock) email.

    In-app notifications are always on. A user without a row gets every kind by email.

    Attributes:
        user_id: Whose preferences these are.
        email_kinds: The kinds that are also emailed.
    """

    __tablename__ = "notification_preferences"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.users.id"), primary_key=True)
    email_kinds: Mapped[list[str]] = mapped_column(ARRAY(Text))


class EmailMessage(Base):
    """An email the system "sent": stored for admins to read, never delivered.

    Attributes:
        id: UUIDv7.
        to_address: The recipient.
        subject: The subject line.
        body_text: The plain-text body.
        kind: The topic of the event behind it.
        event_id: The outbox event it came from; unique per address.
        created_at: When it was written.
    """

    __tablename__ = "email_outbox"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=text("uuidv7()"))
    to_address: Mapped[str]
    subject: Mapped[str]
    body_text: Mapped[str]
    kind: Mapped[Topic] = mapped_column(TextEnum(Topic))
    event_id: Mapped[uuid.UUID | None]
    created_at: Mapped[datetime]
