"""Routes of announcements and their reactions (`/announcements`).

Everyone signed in reads the feed and reacts; writing, publishing, archiving and deleting drafts
need `announcements.manage` (HR and admins). Creates accept an `Idempotency-Key`; edits need
`If-Match`. Reacting is idempotent and answers with the post's reaction counts.
"""

import uuid
from http import HTTPStatus
from typing import Annotated, Final

from fastapi import APIRouter, Query, Response
from fastapi.responses import JSONResponse

from verve.core.context import CurrentPrincipal
from verve.core.db import SessionDep
from verve.core.etag import IfMatchDep, set_etag
from verve.core.idempotency import IdempotencyDep
from verve.core.pagination import CursorQuery, Page
from verve.core.permissions import Permission, require
from verve.core.security import Principal
from verve.modules.comms import service
from verve.modules.comms.models import AnnouncementStatus, ReactionKind
from verve.modules.comms.schemas import (
    Announcement,
    AnnouncementCreate,
    AnnouncementUpdate,
    PublishRequest,
    ReactionCount,
)

DEFAULT_FEED_LIMIT: Final = 20
MAX_FEED_LIMIT: Final = 50

router = APIRouter(prefix="/announcements", tags=["announcements"])

Editor = Annotated[Principal, require(Permission.ANNOUNCEMENTS_MANAGE)]
FeedLimit = Annotated[
    int,
    Query(ge=1, le=MAX_FEED_LIMIT, description="How many posts to return (1-50)."),
]


@router.get("", name="list_announcements")
async def list_announcements(
    principal: CurrentPrincipal,
    session: SessionDep,
    status: Annotated[
        AnnouncementStatus | None,
        Query(
            description="Published posts when left out; `draft`, `scheduled` and `archived` "
            "need `announcements.manage`."
        ),
    ] = None,
    cursor: CursorQuery = None,
    limit: FeedLimit = DEFAULT_FEED_LIMIT,
) -> Page[Announcement]:
    """List the feed: the pinned post first, then the newest; or the posts of one status."""
    items, next_cursor = await service.list_announcements(
        session, principal, status=status, cursor=cursor, limit=limit
    )
    return Page[Announcement](items=items, next_cursor=next_cursor)


@router.post(
    "",
    name="create_announcement",
    status_code=HTTPStatus.CREATED,
    response_model=Announcement,
)
async def create_announcement(
    body: AnnouncementCreate,
    principal: Editor,
    session: SessionDep,
    idempotency: IdempotencyDep,
    response: Response,
) -> Announcement | JSONResponse:
    """Save a new post as a draft."""
    replayed = await idempotency.replay(session, body)
    if replayed is not None:
        return replayed
    post = await service.create_announcement(session, principal, body)
    await idempotency.save(session, HTTPStatus.CREATED, post)
    set_etag(response, post.version)
    return post


@router.get("/{announcement_id}", name="get_announcement")
async def get_announcement(
    announcement_id: uuid.UUID,
    principal: CurrentPrincipal,
    session: SessionDep,
    response: Response,
) -> Announcement:
    """Return one post you may see, with its `ETag`."""
    post = await service.get_announcement(session, principal, announcement_id)
    set_etag(response, post.version)
    return post


@router.patch("/{announcement_id}", name="update_announcement")
async def update_announcement(
    announcement_id: uuid.UUID,
    body: AnnouncementUpdate,
    principal: Editor,
    if_match: IfMatchDep,
    session: SessionDep,
    response: Response,
) -> Announcement:
    """Change a post, or pin or unpin it; needs `If-Match` (audited)."""
    post = await service.update_announcement(session, principal, announcement_id, body, if_match)
    set_etag(response, post.version)
    return post


@router.delete("/{announcement_id}", name="delete_announcement", status_code=HTTPStatus.NO_CONTENT)
async def delete_announcement(
    announcement_id: uuid.UUID, _editor: Editor, session: SessionDep
) -> None:
    """Delete a draft; posts that went out are archived instead."""
    await service.delete_announcement(session, announcement_id)


@router.post("/{announcement_id}/publish", name="publish_announcement")
async def publish_announcement(
    announcement_id: uuid.UUID,
    body: PublishRequest,
    principal: Editor,
    session: SessionDep,
    response: Response,
) -> Announcement:
    """Publish a draft or scheduled post now, or schedule it for `publish_at`; pin it if asked."""
    post = await service.publish_announcement(session, principal, announcement_id, body)
    set_etag(response, post.version)
    return post


@router.post("/{announcement_id}/archive", name="archive_announcement")
async def archive_announcement(
    announcement_id: uuid.UUID, principal: Editor, session: SessionDep, response: Response
) -> Announcement:
    """Take a scheduled or published post down; it loses its pin."""
    post = await service.archive_announcement(session, principal, announcement_id)
    set_etag(response, post.version)
    return post


@router.put("/{announcement_id}/reactions/{kind}", name="add_reaction")
async def add_reaction(
    announcement_id: uuid.UUID,
    kind: ReactionKind,
    principal: CurrentPrincipal,
    session: SessionDep,
) -> list[ReactionCount]:
    """React to a published post; doing it again changes nothing. Returns the counts."""
    return await service.add_reaction(session, principal, announcement_id, kind)


@router.delete("/{announcement_id}/reactions/{kind}", name="remove_reaction")
async def remove_reaction(
    announcement_id: uuid.UUID,
    kind: ReactionKind,
    principal: CurrentPrincipal,
    session: SessionDep,
) -> list[ReactionCount]:
    """Take a reaction back; doing it again changes nothing. Returns the counts."""
    return await service.remove_reaction(session, principal, announcement_id, kind)
