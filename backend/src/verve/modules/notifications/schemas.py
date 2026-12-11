"""Request and response bodies of the notifications module."""

import uuid

from pydantic import BaseModel, Field

from verve.core.schemas import Instant
from verve.modules.events.models import Topic


class NotificationItem(BaseModel):
    """A notification in the inbox.

    Attributes:
        id: Its id.
        kind: What it is about.
        title: One line.
        body: More detail.
        link: Where in the app it leads.
        created_at: When it arrived.
        read_at: When it was marked read, or `null` while unread.
    """

    id: uuid.UUID
    kind: Topic
    title: str
    body: str
    link: str | None
    created_at: Instant
    read_at: Instant | None


class NotificationPage(BaseModel):
    """One page of the inbox, newest first, with the unread count for the badge.

    Attributes:
        items: The notifications.
        next_cursor: Pass it as `cursor` for the next page; `null` on the last page.
        unread: How many notifications are unread in total.
    """

    items: list[NotificationItem]
    next_cursor: str | None
    unread: int


class ReadAllResult(BaseModel):
    """The result of marking everything read.

    Attributes:
        marked: How many notifications were unread and are now read.
    """

    marked: int


class StreamNotification(BaseModel):
    """The data of a `notification` event on the stream.

    Attributes:
        id: The notification's id.
        kind: What it is about.
        title: One line.
        link: Where in the app it leads.
        created_at: When it arrived.
        unread: How many notifications are unread now, for the badge.
    """

    id: uuid.UUID
    kind: Topic
    title: str
    link: str | None
    created_at: Instant
    unread: int


class NotificationPreferences(BaseModel):
    """Which kinds of notification also arrive by (mock) email. In-app is always on.

    Attributes:
        email_kinds: The kinds that are also emailed.
        available_kinds: Every kind there is.
    """

    email_kinds: list[Topic]
    available_kinds: list[Topic]


class PreferencesUpdate(BaseModel):
    """New email preferences.

    Attributes:
        email_kinds: The kinds to receive by email; the rest arrive in the app only.
    """

    email_kinds: list[Topic] = Field(max_length=len(Topic))
