"""Who hears of each performance event, and what they read.

`RECIPIENTS` and `TEXTS` map each performance topic to its rules; the notifications registry
merges them with the other modules'. A topic without rules has no messages, and the notify
consumer refuses its events.

A submitted self review reaches the reviewer, or every HR user (but the reviewee) when there is
no reviewer or the reviewer can no longer sign in; a completed review reaches the reviewee.
"""

from collections.abc import Mapping
from typing import Any, Final

from sqlalchemy.ext.asyncio import AsyncSession

from verve.modules.events.models import Topic
from verve.modules.notifications.rules import (
    Recipient,
    RecipientRule,
    TextRule,
    Wording,
    date_text,
    hr_users,
    users_of,
)

REVIEWS_LINK: Final = "/app/performance/reviews"


async def _reviewer(session: AsyncSession, payload: Mapping[str, Any]) -> list[Recipient]:
    """The reviewer, or HR when there is none or the reviewer can no longer sign in."""
    reviewers = await users_of(session, [payload.get("reviewer_id")])
    return reviewers or await hr_users(session, payload.get("employee_id"))


async def _reviewee(session: AsyncSession, payload: Mapping[str, Any]) -> list[Recipient]:
    return await users_of(session, [payload.get("employee_id")])


def _self_submitted(payload: Mapping[str, Any]) -> Wording:
    return Wording(
        title=f"{payload['employee_name']} submitted their self review",
        body=f"{payload['cycle_name']}: the manager's review is due "
        f"{date_text(payload['manager_due'])}.",
        link=REVIEWS_LINK,
    )


def _completed(payload: Mapping[str, Any]) -> Wording:
    return Wording(
        title=f"Your {payload['cycle_name']} review is complete",
        body=f"{payload['completed_by_name']} completed it.",
        link=REVIEWS_LINK,
    )


RECIPIENTS: Final[Mapping[Topic, RecipientRule]] = {
    Topic.REVIEW_SELF_SUBMITTED: _reviewer,
    Topic.REVIEW_COMPLETED: _reviewee,
}
TEXTS: Final[Mapping[Topic, TextRule]] = {
    Topic.REVIEW_SELF_SUBMITTED: _self_submitted,
    Topic.REVIEW_COMPLETED: _completed,
}
