"""Request and response bodies of announcements and their reactions.

Partial updates (`AnnouncementUpdate`) change only the fields the request sends, and refuse
`null`. Once a post is published, its audience and priority no longer change.
"""

import uuid
from typing import Annotated, Final, Self

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    Field,
    StringConstraints,
    model_validator,
)

from verve.core.schemas import Instant
from verve.modules.comms.models import (
    AnnouncementPriority,
    AnnouncementStatus,
    AudienceKind,
    ReactionKind,
)
from verve.modules.org.schemas import EmployeeCard

MAX_AUDIENCE_IDS: Final = 50
MAX_BODY_LENGTH: Final = 20_000


def _not_blank(text: str) -> str:
    # The body keeps its own spacing, which Markdown may need, but must say something.
    if not text.strip():
        raise ValueError("must not be blank")
    return text


Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=140)]
Body = Annotated[
    str, StringConstraints(min_length=1, max_length=MAX_BODY_LENGTH), AfterValidator(_not_blank)
]
AudienceIds = Annotated[
    list[uuid.UUID],
    Field(
        max_length=MAX_AUDIENCE_IDS,
        description="The departments or offices the post is for; empty for everyone.",
    ),
]


def _check_audience(audience: AudienceKind, audience_ids: list[uuid.UUID]) -> None:
    if (audience is AudienceKind.EVERYONE) != (not audience_ids):
        raise ValueError(
            "audience_ids must be empty for everyone, and name at least one department or office "
            "otherwise"
        )
    if len(set(audience_ids)) != len(audience_ids):
        raise ValueError("audience_ids must not repeat an id")


class ReactionCount(BaseModel):
    """How many people reacted to a post in one way.

    Attributes:
        kind: The reaction.
        count: How many people reacted so.
        mine: Whether you are one of them.
    """

    kind: ReactionKind
    count: int
    mine: bool


class Announcement(BaseModel):
    """A company announcement.

    Attributes:
        id: Its id.
        title: Its title.
        body_md: Its text, in Markdown.
        priority: `normal` or `important`; important posts also notify their audience.
        pinned: Whether it is the pinned post (or, while scheduled, will be once it is out).
        audience: `everyone`, `departments` or `locations`.
        audience_ids: The departments or offices it is for; empty for everyone.
        audience_names: Their names, in the same order.
        status: `draft`, `scheduled`, `published` or `archived`.
        publish_at: When a scheduled post goes out.
        published_at: When it went out.
        author: Who wrote it, if they are an employee.
        reactions: The reactions it has, one entry per kind that anyone used.
        created_at: When it was written.
        updated_at: When it last changed.
        version: For `If-Match`.
    """

    id: uuid.UUID
    title: str
    body_md: str
    priority: AnnouncementPriority
    pinned: bool
    audience: AudienceKind
    audience_ids: list[uuid.UUID]
    audience_names: list[str]
    status: AnnouncementStatus
    publish_at: Instant | None
    published_at: Instant | None
    author: EmployeeCard | None
    reactions: list[ReactionCount]
    created_at: Instant
    updated_at: Instant
    version: int


class AnnouncementCreate(BaseModel):
    """A new post, saved as a draft; publishing (now or later) and pinning come next.

    Attributes:
        title: Its title, 3 to 140 characters.
        body_md: Its text in Markdown, up to 20,000 characters.
        priority: `important` also notifies the audience when it is published.
        audience: Who it is for.
        audience_ids: The departments (or offices) it is for; empty for everyone.
    """

    title: Title
    body_md: Body
    priority: AnnouncementPriority = AnnouncementPriority.NORMAL
    audience: AudienceKind = AudienceKind.EVERYONE
    audience_ids: AudienceIds = Field(default_factory=list)

    @model_validator(mode="after")
    def _audience_matches(self) -> Self:
        _check_audience(self.audience, self.audience_ids)
        return self


class AnnouncementUpdate(BaseModel):
    """Changes to a post; only the fields sent change.

    The audience and the priority change only before the post is published. The pin applies to
    scheduled and published posts: pinning one unpins the current pinned post.

    Attributes:
        title: Its title.
        body_md: Its text.
        priority: `normal` or `important`.
        pinned: Whether it is the pinned post.
        audience: Who it is for; send `audience_ids` with it.
        audience_ids: The departments or offices it is for.
    """

    title: Title | None = None
    body_md: Body | None = None
    priority: AnnouncementPriority | None = None
    pinned: bool | None = None
    audience: AudienceKind | None = None
    audience_ids: AudienceIds | None = None

    @model_validator(mode="after")
    def _refuse_null(self) -> Self:
        for field in sorted(self.model_fields_set):
            if getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null; leave it out to keep the current value")
        if self.audience is not None and self.audience_ids is not None:
            _check_audience(self.audience, self.audience_ids)
        return self


class PublishRequest(BaseModel):
    """When to publish a draft or scheduled post, and whether to pin it.

    Attributes:
        publish_at: When it goes out, at least a minute from now; now when left out.
        pinned: Whether it is the pinned post: published now, it replaces the current pin at
            once; scheduled, it takes the pin when it goes out. Left out, it stays as it is.
    """

    publish_at: AwareDatetime | None = None
    pinned: bool | None = None
