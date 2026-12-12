"""Tables of the comms module (migration 0013)."""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import ForeignKey, Uuid
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from verve.core.models import Base, Entity, TextEnum


class AnnouncementStatus(StrEnum):
    """Where a post stands: being written, waiting for its time, out, or taken down."""

    DRAFT = "draft"
    SCHEDULED = "scheduled"
    PUBLISHED = "published"
    ARCHIVED = "archived"


class AnnouncementPriority(StrEnum):
    """How much a post matters: an important one also notifies its audience."""

    NORMAL = "normal"
    IMPORTANT = "important"


class AudienceKind(StrEnum):
    """Who a post is for: everyone, some departments, or some offices."""

    EVERYONE = "everyone"
    DEPARTMENTS = "departments"
    LOCATIONS = "locations"


class ReactionKind(StrEnum):
    """The reactions a post can get."""

    THUMBS_UP = "thumbs_up"
    HEART = "heart"
    PARTY = "party"
    CLAP = "clap"
    BULB = "bulb"


class Announcement(Entity, Base):
    """A company announcement.

    Attributes:
        title: Its title.
        body_md: Its text, in Markdown.
        priority: Normal or important.
        pinned: Whether it is (or, while scheduled, will be) the pinned post.
        audience: Who it is for.
        audience_ids: The departments or offices it is for; empty for everyone.
        status: Draft, scheduled, published or archived.
        publish_at: When a scheduled post goes out.
        published_at: When it went out.
        notified_at: When its audience was notified; important posts only, and only once.
        author_id: The user who wrote it.
    """

    __tablename__ = "announcements"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    title: Mapped[str]
    body_md: Mapped[str]
    priority: Mapped[AnnouncementPriority] = mapped_column(TextEnum(AnnouncementPriority))
    pinned: Mapped[bool]
    audience: Mapped[AudienceKind] = mapped_column(TextEnum(AudienceKind))
    audience_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid))
    status: Mapped[AnnouncementStatus] = mapped_column(TextEnum(AnnouncementStatus))
    publish_at: Mapped[datetime | None]
    published_at: Mapped[datetime | None]
    notified_at: Mapped[datetime | None]
    author_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.users.id"))


class AnnouncementReaction(Base):
    """One person's reaction of one kind to a post; private to them.

    Attributes:
        announcement_id: The post.
        user_id: Who reacted.
        kind: The reaction.
        created_at: When.
    """

    __tablename__ = "announcement_reactions"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    announcement_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("app.announcements.id"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.users.id"), primary_key=True)
    kind: Mapped[ReactionKind] = mapped_column(TextEnum(ReactionKind), primary_key=True)
    created_at: Mapped[datetime]
