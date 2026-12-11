"""What each event says: the titles, texts and links of notifications and emails."""

from typing import Any, Final

import pytest

from verve.modules.events.models import Topic
from verve.modules.notifications.messages import (
    RECIPIENTS,
    TEXTS,
    date_text,
    days_text,
    range_text,
)

PRIYA: Final = "019a0000-0000-7000-8000-000000000001"
LEAVE: Final[dict[str, Any]] = {
    "code": "LV-0155",
    "employee_id": PRIYA,
    "employee_name": "Priya Nair",
    "leave_type": "Casual leave",
    "start_date": "2026-11-02",
    "end_date": "2026-11-03",
    "days": "2.00",
}


@pytest.mark.parametrize(
    ("days", "text"),
    [
        ("1.00", "1 day"),
        ("2", "2 days"),
        ("0.5", "0.5 days"),
        ("1.50", "1.5 days"),
        ("x", "x days"),
    ],
)
def test_days_read_naturally(days: str, text: str) -> None:
    assert days_text(days) == text


def test_dates_and_ranges_read_naturally() -> None:
    assert date_text("2026-11-02") == "Mon 2 Nov 2026"
    assert range_text("2026-11-02", "2026-11-02") == "Mon 2 Nov 2026"
    assert range_text("2026-11-02", "2026-11-04") == "Mon 2 Nov 2026 to Wed 4 Nov 2026"


@pytest.mark.parametrize(
    ("topic", "payload", "title", "body", "link"),
    [
        (
            Topic.LEAVE_REQUESTED,
            LEAVE,
            "Priya Nair asked for 2 days off",
            "Casual leave, Mon 2 Nov 2026 to Tue 3 Nov 2026 (LV-0155).",
            "/app/approvals",
        ),
        (
            Topic.LEAVE_DECIDED,
            LEAVE | {"decision": "approved", "note": "Enjoy"},
            "Your leave LV-0155 was approved",
            "Casual leave, Mon 2 Nov 2026 to Tue 3 Nov 2026. Note: Enjoy",
            "/app/leave",
        ),
        (
            Topic.LEAVE_DECIDED,
            LEAVE | {"decision": "rejected", "note": None},
            "Your leave LV-0155 was rejected",
            "Casual leave, Mon 2 Nov 2026 to Tue 3 Nov 2026.",
            "/app/leave",
        ),
        (
            Topic.LEAVE_CANCELLED,
            LEAVE | {"was": "pending"},
            "Priya Nair cancelled leave LV-0155",
            "Mon 2 Nov 2026 to Tue 3 Nov 2026 is no longer off.",
            "/app/approvals",
        ),
        (
            Topic.LEAVE_CANCELLED,
            LEAVE | {"was": "approved"},
            "Priya Nair cancelled leave LV-0155",
            "Mon 2 Nov 2026 to Tue 3 Nov 2026 is no longer off.",
            "/app/leave/calendar",
        ),
        (
            Topic.LEAVE_WITHDRAWN,
            LEAVE | {"end_date": "2026-11-02", "days_returned": "1.00"},
            "Priya Nair is back early from leave LV-0155",
            "The leave now ends on Mon 2 Nov 2026; 1 day returned to the balance.",
            "/app/leave/calendar",
        ),
        (
            Topic.REGULARISATION_REQUESTED,
            {"employee_name": "Priya Nair", "work_date": "2026-10-19"},
            "Priya Nair asked to correct their attendance",
            "For Mon 19 Oct 2026.",
            "/app/approvals",
        ),
        (
            Topic.REGULARISATION_DECIDED,
            {"work_date": "2026-10-19", "decision": "rejected", "note": "No badge record"},
            "Your attendance correction was rejected",
            "For Mon 19 Oct 2026. Note: No badge record",
            "/app/attendance",
        ),
        (
            Topic.APPROVAL_REMINDER,
            {"employee_name": "Priya Nair", "due_on": "2026-10-28"},
            "Priya Nair's request is waiting for your decision",
            "It is due Wed 28 Oct 2026.",
            "/app/approvals",
        ),
        (
            Topic.EMPLOYEE_EXITED,
            {"employee_name": "Priya Nair", "employee_id": PRIYA, "exit_date": "2026-12-25"},
            "Priya Nair has left",
            "Their last working day was Fri 25 Dec 2026.",
            f"/app/people/{PRIYA}",
        ),
    ],
)
def test_each_event_has_its_words(
    topic: Topic, payload: dict[str, Any], title: str, body: str, link: str
) -> None:
    words = TEXTS[topic](payload)

    assert (words.title, words.body, words.link) == (title, body, link)


def test_every_topic_has_recipients_and_words() -> None:
    assert set(RECIPIENTS) == set(TEXTS) == set(Topic)
