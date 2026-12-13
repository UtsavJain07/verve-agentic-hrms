"""What recruiting events say: the titles people read, and the emails candidates get."""

import re
from typing import Any, Final

import pytest

from verve.modules.events.models import DomainEvent, Topic
from verve.modules.recruiting.messages import EXTERNAL_EMAILS, TEXTS

JOB: Final = "01900000-0000-7000-8000-000000000001"
APPLICATION: Final = "01900000-0000-7000-8000-000000000002"
INTERVIEW: Final = "01900000-0000-7000-8000-000000000003"
# The six pronouns messages never use, spelled so that a search for them finds no line here.
PRONOUNS: Final = re.compile(r"\bs?h(e|im|is|er|ers)\b", re.IGNORECASE)
INTERVIEW_EVENT: Final[dict[str, Any]] = {
    "interview_id": INTERVIEW,
    "application_id": APPLICATION,
    "requisition_id": JOB,
    "job_title": "Senior Backend Engineer",
    "candidate_name": "Ada Probe",
    "candidate_email": "ada.probe@example.com",
    "kind": "case_study",
    "starts_at": "2026-10-27T04:30:00Z",
    "ends_at": "2026-10-27T05:30:00Z",
    "mode": "onsite",
    "where": "Bengaluru office, Bengaluru",
    "panel_ids": [],
    "organizer_name": "Arjun Mehta",
    "organizer_email": "arjun.mehta@example.com",
    "sequence": 1,
    "stamp": "2026-10-26T04:30:00Z",
    "company_name": "Azulejo Labs",
}
OFFER_EVENT: Final[dict[str, Any]] = {
    "requisition_id": JOB,
    "application_id": APPLICATION,
    "job_title": "Senior Backend Engineer",
    "candidate_name": "Ada Probe",
    "candidate_email": "ada.probe@example.com",
}


@pytest.mark.parametrize(
    ("topic", "payload", "title"),
    [
        (
            Topic.REQUISITION_REQUESTED,
            {"employee_name": "Arjun Mehta", "title": "Senior Backend Engineer"},
            "Arjun Mehta asks to open Senior Backend Engineer",
        ),
        (
            Topic.REQUISITION_DECIDED,
            {"requisition_id": JOB, "title": "Senior Backend Engineer", "decision": "approved"},
            "Senior Backend Engineer is approved and open",
        ),
        (
            Topic.REQUISITION_DECIDED,
            {"requisition_id": JOB, "title": "Senior Backend Engineer", "decision": "rejected"},
            "Senior Backend Engineer went back to draft",
        ),
        (
            Topic.INTERVIEW_SCHEDULED,
            INTERVIEW_EVENT | {"rescheduled": False},
            "Interview with Ada Probe on Tue 27 Oct 2026, 10:00 IST",
        ),
        (
            Topic.INTERVIEW_SCHEDULED,
            INTERVIEW_EVENT | {"rescheduled": True},
            "New time for the interview with Ada Probe",
        ),
        (
            Topic.INTERVIEW_CANCELLED,
            INTERVIEW_EVENT | {"reason": "The panel is away."},
            "The interview with Ada Probe on Tue 27 Oct 2026 is cancelled",
        ),
        (
            Topic.OFFER_SENT,
            OFFER_EVENT,
            "The offer to Ada Probe for Senior Backend Engineer was sent",
        ),
        (
            Topic.OFFER_DECIDED,
            OFFER_EVENT | {"decision": "accepted"},
            "Ada Probe accepted the offer for Senior Backend Engineer",
        ),
        (
            Topic.OFFER_DECIDED,
            OFFER_EVENT | {"decision": "declined"},
            "Ada Probe declined the offer for Senior Backend Engineer",
        ),
        (
            Topic.OFFER_DECIDED,
            OFFER_EVENT | {"decision": "withdrawn"},
            "The offer to Ada Probe was withdrawn",
        ),
    ],
)
def test_each_event_reads_as_its_title(topic: Topic, payload: dict[str, Any], title: str) -> None:
    words = TEXTS[topic](payload)

    assert words.title == title
    assert not PRONOUNS.search(f"{words.title} {words.body}")
    assert "₹" not in words.body


def test_a_rejected_requisition_carries_the_note() -> None:
    words = TEXTS[Topic.REQUISITION_DECIDED](
        {"requisition_id": JOB, "title": "Probe", "decision": "rejected", "note": "Not now."}
    )

    assert words.body.endswith("Note: Not now.")
    assert words.link == f"/app/recruiting/jobs/{JOB}"


async def test_the_invite_says_where_and_ends_with_its_calendar_entry() -> None:
    event = DomainEvent(
        topic=Topic.INTERVIEW_SCHEDULED, payload=INTERVIEW_EVENT | {"rescheduled": True}
    )

    (email,) = await EXTERNAL_EMAILS[Topic.INTERVIEW_SCHEDULED](None, event)  # type: ignore[arg-type]

    assert email.to == "ada.probe@example.com"
    assert (
        "Your case study for Senior Backend Engineer is on Tue 27 Oct 2026, 10:00 IST" in email.body
    )
    assert "at the office: Bengaluru office, Bengaluru." in email.body
    assert "This replaces the time we sent before." in email.body
    assert email.body.endswith("END:VCALENDAR\r\n")
    assert "SEQUENCE:1\r\n" in email.body


async def test_no_email_goes_out_without_a_candidate_address() -> None:
    for topic, rule in EXTERNAL_EMAILS.items():
        event = DomainEvent(topic=topic, payload={"candidate_email": None})
        assert await rule(None, event) == []  # type: ignore[arg-type]
