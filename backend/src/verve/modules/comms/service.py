"""Announcements: drafts, publishing now or on a schedule, the pinned post, reactions, the feed.

A post is written as a draft, then published at once or scheduled; `publish_due` is the
five-minute job that publishes scheduled posts. Once a post is out, its audience and priority stay
as they were, while its title, text and pin may still change. At most one published post is
pinned: pinning another unpins the old one first, in the same transaction. An important post
notifies its audience once, when it is published. Every change is audited.

Row-level security decides which posts a caller sees. Who reacted is private to each person, so
the counts, and the authors' and audiences' names, are read in a `system` block that returns
ids, names and counts only.
"""

import uuid
from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import datetime, timedelta
from typing import Any, Final

from sqlalchemy import delete, func, select, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.db import session_clock
from verve.core.errors import Conflict, Forbidden, NotFound, ValidationFailed
from verve.core.etag import check_version
from verve.core.pagination import KeyParser, decode_cursor, key_text, key_uuid, page_of
from verve.core.permissions import Permission, has_permission
from verve.core.rls import system_role
from verve.core.security import Principal
from verve.modules.audit import service as audit
from verve.modules.comms.models import Announcement as PostRow
from verve.modules.comms.models import (
    AnnouncementPriority,
    AnnouncementStatus,
    AudienceKind,
    ReactionKind,
)
from verve.modules.comms.models import AnnouncementReaction as ReactionRow
from verve.modules.comms.schemas import (
    Announcement,
    AnnouncementCreate,
    AnnouncementUpdate,
    PublishRequest,
    ReactionCount,
)
from verve.modules.events.models import Topic
from verve.modules.events.service import Aggregate, record_event
from verve.modules.identity.models import User
from verve.modules.org.cards import full_name, load_cards
from verve.modules.org.models import Department, Employee, Location
from verve.modules.org.schemas import EmployeeCard

NO_SUCH_POST: Final = "There is no such announcement."
# A post is scheduled at least this far ahead; sooner, it is published now.
MIN_LEAD: Final = timedelta(minutes=1)
# What a post's audit entries show; a body is shown only when it changes.
AUDITED_FIELDS: Final = ("title", "priority", "pinned", "audience", "audience_ids", "status")
# Fixed once a post is out.
LOCKED_FIELDS: Final = frozenset({"priority", "audience", "audience_ids"})
# Reactions are listed in the order of their kinds.
KIND_ORDER: Final = {kind: index for index, kind in enumerate(ReactionKind)}
SHOWN_TO_EDITORS_ONLY: Final = frozenset(
    {AnnouncementStatus.DRAFT, AnnouncementStatus.SCHEDULED, AnnouncementStatus.ARCHIVED}
)


class AnnouncementState(Conflict):
    """The post is not in a state that allows this, such as a new audience once it is out (409)."""

    slug = "announcement-state"
    title = "Announcement state"


class AudienceInvalid(ValidationFailed):
    """A department or office of the audience does not exist (422)."""

    slug = "audience-invalid"
    title = "Audience invalid"


class PublishInPast(ValidationFailed):
    """A post is scheduled for less than a minute from now (422)."""

    slug = "publish-in-past"
    title = "Publish time in the past"


# The feed and the editors' lists


def key_flag(value: object) -> bool:
    """Cursor key parser for true or false."""
    if not isinstance(value, bool):
        raise TypeError("expected true or false")
    return value


def key_instant(value: object) -> datetime:
    """Cursor key parser for instants, with their offset."""
    instant = datetime.fromisoformat(key_text(value))
    if instant.tzinfo is None:
        raise ValueError("expected an offset")
    return instant


async def list_announcements(
    session: AsyncSession,
    principal: Principal,
    *,
    status: AnnouncementStatus | None,
    cursor: str | None,
    limit: int,
) -> tuple[list[Announcement], str | None]:
    """Return one page of the feed, or of the drafts, scheduled or archived posts.

    The feed (`published`, the default) shows the pinned post first, then the newest; scheduled
    posts come in the order they go out, drafts and archived posts most recently changed first.

    Raises:
        Forbidden: If another status than `published` is asked for without
            `announcements.manage`.
        InvalidCursor: If the cursor belongs to another listing.
    """
    wanted = status or AnnouncementStatus.PUBLISHED
    if wanted in SHOWN_TO_EDITORS_ONLY and not has_permission(
        principal, Permission.ANNOUNCEMENTS_MANAGE
    ):
        raise Forbidden(
            "Only those who manage announcements see drafts, scheduled and archived posts."
        )
    keys, parsers, descending = _listing_keys(wanted)
    listing = f"announcements:{wanted}"
    query = select(PostRow).where(PostRow.status == wanted)
    if cursor is not None:
        after = tuple_(*decode_cursor(cursor, listing, parsers))
        query = query.where(tuple_(*keys) < after if descending else tuple_(*keys) > after)
    order = [key.desc() if descending else key.asc() for key in keys]
    rows = (await session.scalars(query.order_by(*order).limit(limit + 1))).all()
    page, next_cursor = page_of(
        rows, limit, listing, lambda row: [_key_value(getattr(row, key.key)) for key in keys]
    )
    return await to_announcements(session, principal, page), next_cursor


def _listing_keys(
    status: AnnouncementStatus,
) -> tuple[list[Any], tuple[KeyParser, ...], bool]:
    """Return a listing's sort columns, their cursor parsers, and whether it runs backwards."""
    if status is AnnouncementStatus.PUBLISHED:
        keys = [PostRow.pinned, PostRow.published_at, PostRow.id]
        return keys, (key_flag, key_instant, key_uuid), True
    if status is AnnouncementStatus.SCHEDULED:
        return [PostRow.publish_at, PostRow.id], (key_instant, key_uuid), False
    return [PostRow.updated_at, PostRow.id], (key_instant, key_uuid), True


def _key_value(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    return value


async def get_announcement(
    session: AsyncSession, principal: Principal, announcement_id: uuid.UUID
) -> Announcement:
    """Return one post the caller may see.

    Raises:
        NotFound: If there is no such post, or the caller may not see it.
    """
    row = await _post(session, announcement_id)
    return (await to_announcements(session, principal, [row]))[0]


# Writing


async def create_announcement(
    session: AsyncSession, principal: Principal, post: AnnouncementCreate
) -> Announcement:
    """Save a new post as a draft.

    Raises:
        AudienceInvalid: If a department or office of the audience does not exist.
    """
    await _check_audience(session, post.audience, post.audience_ids)
    row = PostRow(
        title=post.title,
        body_md=post.body_md,
        priority=post.priority,
        pinned=False,
        audience=post.audience,
        audience_ids=list(post.audience_ids),
        status=AnnouncementStatus.DRAFT,
        publish_at=None,
        published_at=None,
        notified_at=None,
        author_id=principal.user_id,
    )
    session.add(row)
    await session.flush()
    await audit.record(
        session,
        action="announcement.created",
        entity_type="announcement",
        entity_id=row.id,
        after=_snapshot(row),
    )
    return (await to_announcements(session, principal, [row]))[0]


async def update_announcement(
    session: AsyncSession,
    principal: Principal,
    announcement_id: uuid.UUID,
    change: AnnouncementUpdate,
    expected_versions: frozenset[int],
) -> Announcement:
    """Change a post, or pin or unpin it; only the fields sent change.

    Raises:
        NotFound: If there is no such post.
        PreconditionFailed: If the post changed since the caller read it.
        AnnouncementState: If the post is archived, the audience or priority of a published post
            would change, or a draft would be pinned.
        ValidationFailed: If the audience and its ids do not match.
        AudienceInvalid: If a department or office of the audience does not exist.
    """
    row = await _post(session, announcement_id)
    check_version(expected_versions, row.version)
    if row.status is AnnouncementStatus.ARCHIVED:
        raise AnnouncementState("An archived post no longer changes.")
    values = {field: getattr(change, field) for field in sorted(change.model_fields_set)}
    if row.status is AnnouncementStatus.PUBLISHED and any(
        values[field] != getattr(row, field) for field in LOCKED_FIELDS & values.keys()
    ):
        raise AnnouncementState("Once a post is out, its audience and priority stay as they are.")
    if values.get("pinned") and row.status is AnnouncementStatus.DRAFT:
        raise AnnouncementState("A draft is pinned when it is published or scheduled.")
    if values.keys() & {"audience", "audience_ids"}:
        audience = values.get("audience", row.audience)
        audience_ids = list(values.get("audience_ids", row.audience_ids))
        _check_audience_shape(audience, audience_ids)
        await _check_audience(session, audience, audience_ids)
        values["audience_ids"] = audience_ids
    if values.get("pinned") and row.status is AnnouncementStatus.PUBLISHED and not row.pinned:
        await _unpin_others(session, row.id)
    before = _snapshot(row, with_body=True)
    for field, value in values.items():
        setattr(row, field, value)
    old, new = audit.changed_fields(before, _snapshot(row, with_body=True))
    if new:
        await session.flush()
        await audit.record(
            session,
            action="announcement.updated",
            entity_type="announcement",
            entity_id=row.id,
            before=old,
            after=new,
        )
    return (await to_announcements(session, principal, [row]))[0]


async def delete_announcement(session: AsyncSession, announcement_id: uuid.UUID) -> None:
    """Delete a draft; a post that went out is archived instead.

    Raises:
        NotFound: If there is no such post.
        AnnouncementState: If the post is not a draft.
    """
    row = await _post(session, announcement_id)
    if row.status is not AnnouncementStatus.DRAFT:
        raise AnnouncementState("Only drafts are deleted; archive a post that went out.")
    before = _snapshot(row)
    await session.delete(row)
    await session.flush()
    await audit.record(
        session,
        action="announcement.deleted",
        entity_type="announcement",
        entity_id=announcement_id,
        before=before,
    )


async def publish_announcement(
    session: AsyncSession,
    principal: Principal,
    announcement_id: uuid.UUID,
    request: PublishRequest,
) -> Announcement:
    """Publish a draft or scheduled post now, or schedule (or reschedule) it.

    Pinning travels with publishing: a post published now and pinned replaces the current pin at
    once; a scheduled one takes the pin when it goes out.

    Raises:
        NotFound: If there is no such post.
        AnnouncementState: If the post is neither a draft nor scheduled.
        PublishInPast: If `publish_at` is less than a minute from now.
    """
    row = await _post(session, announcement_id)
    if row.status not in {AnnouncementStatus.DRAFT, AnnouncementStatus.SCHEDULED}:
        raise AnnouncementState(
            f"Only a draft or scheduled post is published; this one is {row.status}."
        )
    now = session_clock(session).now()
    pinned = row.pinned if request.pinned is None else request.pinned
    before = _snapshot(row) | {"publish_at": row.publish_at}
    if request.publish_at is None:
        await _go_out(session, row, now, pinned=pinned, scheduled=False)
        action = "announcement.published"
    else:
        if request.publish_at < now + MIN_LEAD:
            raise PublishInPast.for_field(
                "/body/publish_at",
                "Schedule a post at least a minute ahead, or leave publish_at out to publish "
                "it now.",
            )
        row.status = AnnouncementStatus.SCHEDULED
        row.publish_at = request.publish_at
        row.pinned = pinned
        await session.flush()
        action = "announcement.scheduled"
    old, new = audit.changed_fields(before, _snapshot(row) | {"publish_at": row.publish_at})
    await audit.record(
        session,
        action=action,
        entity_type="announcement",
        entity_id=row.id,
        before=old,
        after=new,
    )
    return (await to_announcements(session, principal, [row]))[0]


async def archive_announcement(
    session: AsyncSession, principal: Principal, announcement_id: uuid.UUID
) -> Announcement:
    """Take a scheduled or published post down; it loses its pin.

    Raises:
        NotFound: If there is no such post.
        AnnouncementState: If the post is a draft or already archived.
    """
    row = await _post(session, announcement_id)
    if row.status not in {AnnouncementStatus.SCHEDULED, AnnouncementStatus.PUBLISHED}:
        raise AnnouncementState(
            f"Only a scheduled or published post is archived; this one is {row.status}."
        )
    before = _snapshot(row)
    row.status = AnnouncementStatus.ARCHIVED
    row.pinned = False
    await session.flush()
    old, new = audit.changed_fields(before, _snapshot(row))
    await audit.record(
        session,
        action="announcement.archived",
        entity_type="announcement",
        entity_id=row.id,
        before=old,
        after=new,
    )
    return (await to_announcements(session, principal, [row]))[0]


async def publish_due(session: AsyncSession, when: datetime) -> int:
    """Publish the scheduled announcements due by `when`, oldest first.

    A pinned one takes the pin from the current pinned post; when several are due, the last to
    go out keeps it. Posts another worker is publishing are skipped.

    Args:
        session: A session in a `system` context.
        when: The time the job was scheduled for, from the Clock.

    Returns:
        How many were published.
    """
    rows = (
        await session.scalars(
            select(PostRow)
            .where(PostRow.status == AnnouncementStatus.SCHEDULED, PostRow.publish_at <= when)
            .order_by(PostRow.publish_at, PostRow.id)
            .with_for_update(skip_locked=True)
        )
    ).all()
    for row in rows:
        before = _snapshot(row)
        await _go_out(session, row, when, pinned=row.pinned, scheduled=True)
        old, new = audit.changed_fields(before, _snapshot(row))
        await audit.record(
            session,
            action="announcement.published",
            entity_type="announcement",
            entity_id=row.id,
            before=old,
            after=new,
        )
    return len(rows)


async def _go_out(
    session: AsyncSession, row: PostRow, when: datetime, *, pinned: bool, scheduled: bool
) -> None:
    """Publish a post at `when`, pinned or not; an important post notifies once.

    A post published early forgets the time it was scheduled for; one the job publishes keeps it.
    """
    if pinned:
        await _unpin_others(session, row.id)
    row.status = AnnouncementStatus.PUBLISHED
    row.published_at = when
    if not scheduled:
        row.publish_at = None
    row.pinned = pinned
    notify = row.priority is AnnouncementPriority.IMPORTANT and row.notified_at is None
    if notify:
        row.notified_at = when
    await session.flush()
    if notify:
        authors = await _author_names(session, [row.author_id])
        await record_event(
            session,
            Topic.ANNOUNCEMENT_PUBLISHED,
            Aggregate("announcement", row.id),
            {
                "announcement_id": row.id,
                "title": row.title,
                "audience": row.audience,
                "audience_ids": row.audience_ids,
                "author_id": row.author_id,
                "author_name": authors.get(row.author_id),
                "published_at": when,
            },
        )


async def _unpin_others(session: AsyncSession, announcement_id: uuid.UUID) -> None:
    """Unpin the current pinned post, if it is another one, before a new pin is written."""
    current = await session.scalars(
        select(PostRow).where(
            PostRow.pinned,
            PostRow.status == AnnouncementStatus.PUBLISHED,
            PostRow.id != announcement_id,
        )
    )
    for other in current.all():
        other.pinned = False
        # Written now, so the new pin never meets the old one in the unique index.
        await session.flush()
        await audit.record(
            session,
            action="announcement.updated",
            entity_type="announcement",
            entity_id=other.id,
            before={"pinned": True},
            after={"pinned": False},
        )


# Reactions


async def add_reaction(
    session: AsyncSession, principal: Principal, announcement_id: uuid.UUID, kind: ReactionKind
) -> list[ReactionCount]:
    """React to a published post; reacting twice the same way changes nothing.

    Raises:
        NotFound: If there is no such post, or the caller may not see it.
        AnnouncementState: If the post is not published.
    """
    row = await _post(session, announcement_id)
    if row.status is not AnnouncementStatus.PUBLISHED:
        raise AnnouncementState("Only published posts take reactions.")
    await session.execute(
        pg_insert(ReactionRow)
        .values(
            announcement_id=row.id,
            user_id=principal.user_id,
            kind=kind,
            created_at=session_clock(session).now(),
        )
        .on_conflict_do_nothing()
    )
    return (await reaction_counts(session, principal, [row.id])).get(row.id, [])


async def remove_reaction(
    session: AsyncSession, principal: Principal, announcement_id: uuid.UUID, kind: ReactionKind
) -> list[ReactionCount]:
    """Take a reaction back; taking back one never made changes nothing.

    Raises:
        NotFound: If there is no such post, or the caller may not see it.
    """
    row = await _post(session, announcement_id)
    await session.execute(
        delete(ReactionRow).where(
            ReactionRow.announcement_id == row.id,
            ReactionRow.user_id == principal.user_id,
            ReactionRow.kind == kind,
        )
    )
    return (await reaction_counts(session, principal, [row.id])).get(row.id, [])


async def reaction_counts(
    session: AsyncSession, principal: Principal, announcement_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, list[ReactionCount]]:
    """Return each post's reaction counts, kinds in their order, and whether the caller is in.

    One aggregate query in a `system` block, which returns counts only: nobody reads who else
    reacted.
    """
    wanted = set(announcement_ids)
    if not wanted:
        return {}
    mine = func.bool_or(ReactionRow.user_id == principal.user_id)
    async with system_role(session):
        rows = (
            await session.execute(
                select(ReactionRow.announcement_id, ReactionRow.kind, func.count(), mine)
                .where(ReactionRow.announcement_id.in_(wanted))
                .group_by(ReactionRow.announcement_id, ReactionRow.kind)
            )
        ).all()
    counts: defaultdict[uuid.UUID, list[ReactionCount]] = defaultdict(list)
    for post_id, kind, count, is_mine in sorted(rows, key=lambda row: KIND_ORDER[row[1]]):
        counts[post_id].append(ReactionCount(kind=kind, count=count, mine=bool(is_mine)))
    return dict(counts)


# Response bodies


async def to_announcements(
    session: AsyncSession, principal: Principal, rows: Sequence[PostRow]
) -> list[Announcement]:
    """Return the response bodies of posts, with authors, audience names and reactions."""
    if not rows:
        return []
    authors = await _author_cards(session, {row.author_id for row in rows})
    places = await _place_names(session, rows)
    reactions = await reaction_counts(session, principal, [row.id for row in rows])
    return [
        Announcement(
            id=row.id,
            title=row.title,
            body_md=row.body_md,
            priority=row.priority,
            pinned=row.pinned,
            audience=row.audience,
            audience_ids=list(row.audience_ids),
            audience_names=[places.get(place_id, "") for place_id in row.audience_ids],
            status=row.status,
            publish_at=row.publish_at,
            published_at=row.published_at,
            author=authors.get(row.author_id),
            reactions=reactions.get(row.id, []),
            created_at=row.created_at,
            updated_at=row.updated_at,
            version=row.version,
        )
        for row in rows
    ]


async def _authors(
    session: AsyncSession, user_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """Return the employee record of each author who has one, by user id.

    Most people may read only their own user, so the ids are read in a `system` block.
    """
    wanted = set(user_ids)
    async with system_role(session):
        rows = await session.execute(
            select(User.id, User.employee_id).where(
                User.id.in_(wanted), User.employee_id.is_not(None)
            )
        )
        links = rows.all()
    return {user_id: employee_id for user_id, employee_id in links if employee_id is not None}


async def _author_cards(
    session: AsyncSession, user_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, EmployeeCard]:
    links = await _authors(session, user_ids)
    cards = await load_cards(session, links.values())
    return {user_id: cards[employee] for user_id, employee in links.items() if employee in cards}


async def _author_names(
    session: AsyncSession, user_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, str]:
    links = await _authors(session, user_ids)
    rows = await session.execute(
        select(Employee.id, Employee.first_name, Employee.last_name).where(
            Employee.id.in_(set(links.values()))
        )
    )
    names = {employee_id: full_name(first, last) for employee_id, first, last in rows}
    return {user_id: names[employee] for user_id, employee in links.items() if employee in names}


async def _place_names(session: AsyncSession, rows: Sequence[PostRow]) -> dict[uuid.UUID, str]:
    """Return the names of the departments and offices the posts are for, by id."""
    departments = {
        place
        for row in rows
        if row.audience is AudienceKind.DEPARTMENTS
        for place in row.audience_ids
    }
    locations = {
        place
        for row in rows
        if row.audience is AudienceKind.LOCATIONS
        for place in row.audience_ids
    }
    names: dict[uuid.UUID, str] = {}
    async with system_role(session):
        if departments:
            found = await session.execute(
                select(Department.id, Department.name).where(Department.id.in_(departments))
            )
            names |= dict(found.all())
        if locations:
            found = await session.execute(
                select(Location.id, Location.name).where(Location.id.in_(locations))
            )
            names |= dict(found.all())
    return names


async def _post(session: AsyncSession, announcement_id: uuid.UUID) -> PostRow:
    row = await session.get(PostRow, announcement_id)
    if row is None:
        raise NotFound(NO_SUCH_POST)
    return row


def _check_audience_shape(audience: AudienceKind, audience_ids: list[uuid.UUID]) -> None:
    if (audience is AudienceKind.EVERYONE) != (not audience_ids):
        raise ValidationFailed.for_field(
            "/body/audience_ids",
            "audience_ids must be empty for everyone, and name at least one department or office "
            "otherwise.",
        )
    if len(set(audience_ids)) != len(audience_ids):
        raise ValidationFailed.for_field(
            "/body/audience_ids", "audience_ids must not repeat an id."
        )


async def _check_audience(
    session: AsyncSession, audience: AudienceKind, audience_ids: Sequence[uuid.UUID]
) -> None:
    if audience is AudienceKind.EVERYONE:
        return
    table: type[Department] | type[Location]
    table, what = (
        (Department, "department") if audience is AudienceKind.DEPARTMENTS else (Location, "office")
    )
    found = set(await session.scalars(select(table.id).where(table.id.in_(audience_ids))))
    missing = [str(place) for place in audience_ids if place not in found]
    if missing:
        raise AudienceInvalid.for_field(
            "/body/audience_ids", f"There is no {what} with the id {', '.join(missing)}."
        )


def _snapshot(row: PostRow, *, with_body: bool = False) -> dict[str, Any]:
    values = {field: getattr(row, field) for field in AUDITED_FIELDS}
    if with_body:
        values["body_md"] = row.body_md
    return values
