"""What a review's events say, and whom they reach."""

import uuid
from typing import Any, Final

import pytest

from verve.modules.events.models import Topic
from verve.modules.notifications.rules import Recipient
from verve.modules.performance import messages
from verve.modules.performance.messages import RECIPIENTS, TEXTS

PRIYA: Final = str(uuid.uuid4())
ARJUN: Final = str(uuid.uuid4())
REVIEW: Final = {
    "review_id": str(uuid.uuid4()),
    "cycle_id": str(uuid.uuid4()),
    "cycle_name": "H2 2026",
    "employee_id": PRIYA,
    "employee_name": "Priya Nair",
}
ARJUNS_USER: Final = Recipient(uuid.uuid4(), "arjun.mehta@example.com")
HR: Final = Recipient(uuid.uuid4(), "meera.iyer@example.com")


def test_a_submitted_self_review_tells_who_writes_the_managers_review_by_when() -> None:
    words = TEXTS[Topic.REVIEW_SELF_SUBMITTED](
        REVIEW | {"reviewer_id": ARJUN, "manager_due": "2026-11-27"}
    )

    assert (words.title, words.body, words.link) == (
        "Priya Nair submitted their self review",
        "H2 2026: the manager's review is due Fri 27 Nov 2026.",
        "/app/performance/reviews",
    )


def test_a_completed_review_tells_the_reviewee_who_completed_it() -> None:
    words = TEXTS[Topic.REVIEW_COMPLETED](REVIEW | {"completed_by_name": "Arjun Mehta"})

    assert (words.title, words.body, words.link) == (
        "Your H2 2026 review is complete",
        "Arjun Mehta completed it.",
        "/app/performance/reviews",
    )


async def recipients(
    monkeypatch: pytest.MonkeyPatch, topic: Topic, payload: dict[str, Any], active: set[str]
) -> tuple[list[Recipient], list[str]]:
    """Return the recipients of an event, and which lookups found them.

    `active` names the people who can sign in; HR is everyone's fallback.
    """
    used: list[str] = []

    async def users_of(session: Any, employee_ids: list[str | None]) -> list[Recipient]:  # noqa: ARG001
        used.append(f"users of {employee_ids}")
        return [ARJUNS_USER for employee in employee_ids if employee in active]

    async def hr_users(session: Any, except_employee: str | None) -> list[Recipient]:  # noqa: ARG001
        used.append(f"HR but {except_employee}")
        return [HR]

    monkeypatch.setattr(messages, "users_of", users_of)
    monkeypatch.setattr(messages, "hr_users", hr_users)
    return await RECIPIENTS[topic](None, payload), used  # type: ignore[arg-type]


async def test_a_self_review_reaches_the_reviewer(monkeypatch: pytest.MonkeyPatch) -> None:
    found, used = await recipients(
        monkeypatch, Topic.REVIEW_SELF_SUBMITTED, REVIEW | {"reviewer_id": ARJUN}, {ARJUN}
    )

    assert (found, used) == ([ARJUNS_USER], [f"users of [{ARJUN!r}]"])


@pytest.mark.parametrize("reviewer", [None, ARJUN], ids=["no reviewer", "a reviewer who left"])
async def test_a_self_review_reaches_hr_but_the_reviewee_without_a_reviewer_to_sign_in(
    monkeypatch: pytest.MonkeyPatch, reviewer: str | None
) -> None:
    found, used = await recipients(
        monkeypatch, Topic.REVIEW_SELF_SUBMITTED, REVIEW | {"reviewer_id": reviewer}, set()
    )

    assert found == [HR]
    assert used[-1] == f"HR but {PRIYA}"


async def test_a_completed_review_reaches_the_reviewee(monkeypatch: pytest.MonkeyPatch) -> None:
    found, used = await recipients(monkeypatch, Topic.REVIEW_COMPLETED, REVIEW, {PRIYA})

    assert (found, used) == ([ARJUNS_USER], [f"users of [{PRIYA!r}]"])
