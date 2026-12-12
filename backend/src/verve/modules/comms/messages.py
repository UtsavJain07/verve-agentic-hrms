"""Who hears of each announcement event, and what they read.

`RECIPIENTS` and `TEXTS` map each announcement topic to its rules; the notifications registry
merges them with the other modules'. A topic without rules has no messages, and the notify
consumer refuses its events.

Only important posts notify, once, when they are published: every active user in the post's
audience hears of it, except its author.
"""

import uuid
from collections.abc import Mapping
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from verve.modules.comms.models import AudienceKind
from verve.modules.events.models import Topic
from verve.modules.identity.models import User
from verve.modules.notifications.rules import Recipient, RecipientRule, TextRule, Wording
from verve.modules.org.models import Employee, EmployeeStatus

ANNOUNCEMENTS_LINK: Final = "/app/announcements"


async def _audience(session: AsyncSession, payload: Mapping[str, Any]) -> list[Recipient]:
    """Every active user the post is for, in a stable order; its author already knows."""
    query = select(User.id, User.email).where(User.is_active)
    audience = AudienceKind(payload["audience"])
    if audience is not AudienceKind.EVERYONE:
        wanted = [uuid.UUID(value) for value in payload.get("audience_ids") or []]
        place = (
            Employee.department_id if audience is AudienceKind.DEPARTMENTS else Employee.location_id
        )
        query = query.join(Employee, Employee.id == User.employee_id).where(
            Employee.status != EmployeeStatus.EXITED, place.in_(wanted)
        )
    if payload.get("author_id"):
        query = query.where(User.id != uuid.UUID(payload["author_id"]))
    rows = await session.execute(query.order_by(User.id))
    return [Recipient(user_id, email) for user_id, email in rows]


def _published(payload: Mapping[str, Any]) -> Wording:
    author = payload.get("author_name")
    return Wording(
        title=f"Important: {payload['title']}",
        body=f"{author} posted an important announcement."
        if author
        else "An important announcement was posted.",
        link=ANNOUNCEMENTS_LINK,
    )


RECIPIENTS: Final[Mapping[Topic, RecipientRule]] = {Topic.ANNOUNCEMENT_PUBLISHED: _audience}
TEXTS: Final[Mapping[Topic, TextRule]] = {Topic.ANNOUNCEMENT_PUBLISHED: _published}
