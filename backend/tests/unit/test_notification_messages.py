"""What each event says: the titles, texts and links of notifications and emails."""

import uuid
from typing import Any, Final

import pytest

from verve.modules.events.models import DomainEvent, Topic
from verve.modules.events.service import NOTIFIED_TOPICS
from verve.modules.knowledge import messages as knowledge_messages
from verve.modules.notifications import messages
from verve.modules.notifications.messages import (
    RECIPIENTS,
    TEXTS,
    external_emails_for,
    merged,
    messages_for,
)
from verve.modules.notifications.rules import (
    ExternalEmail,
    Recipient,
    date_text,
    days_text,
    range_text,
)

PRIYA: Final = "019a0000-0000-7000-8000-000000000001"
MEERA_USER: Final = "019a0000-0000-7000-8000-000000000003"
POLICY: Final = "019a0000-0000-7000-8000-0000000000d1"
POLICY_VERSION: Final = "019a0000-0000-7000-8000-0000000000f1"
POLICY_LINK: Final = f"/app/knowledge/{POLICY}?version={POLICY_VERSION}"
INGESTED: Final[dict[str, Any]] = {
    "document_id": POLICY,
    "version_id": POLICY_VERSION,
    "title": "Volunteering leave policy",
    "version_number": 1,
    "outcome": "indexed",
    "chunks": 12,
    "embedded": 12,
    "reason": None,
    "uploaded_by": MEERA_USER,
}
CHECK_AND_PUBLISH: Final = "Check its passages in the viewer, then publish it."
NO_TEXT: Final = "No text found: the file may be a scan, and text recognition is not supported."
# Topics people will hear of whose words their modules have still to give: a version that adds
# topics lists them here until its messages arrive.
AWAITING_WORDS: Final[frozenset[Topic]] = frozenset()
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
        (
            Topic.DOCUMENT_INGESTED,
            INGESTED,
            "Volunteering leave policy v1 is ready to publish (12 passages)",
            CHECK_AND_PUBLISH,
            POLICY_LINK,
        ),
        (
            Topic.DOCUMENT_INGESTED,
            INGESTED | {"chunks": 1, "embedded": 1},
            "Volunteering leave policy v1 is ready to publish (1 passage)",
            CHECK_AND_PUBLISH,
            POLICY_LINK,
        ),
        (
            Topic.DOCUMENT_INGESTED,
            INGESTED | {"version_number": 2, "embedded": 9},
            "Volunteering leave policy v2 is ready to publish (12 passages)",
            f"{CHECK_AND_PUBLISH} 3 passages still wait for their embeddings; keyword search "
            "finds them meanwhile.",
            POLICY_LINK,
        ),
        (
            Topic.DOCUMENT_INGESTED,
            INGESTED | {"outcome": "failed", "chunks": 0, "embedded": 0, "reason": NO_TEXT},
            f"Volunteering leave policy v1 could not be read: {NO_TEXT}",
            "Upload a copy that can be read: a PDF with a text layer, a Word document without a "
            "password, Markdown or plain text.",
            POLICY_LINK,
        ),
    ],
)
def test_each_event_has_its_words(
    topic: Topic, payload: dict[str, Any], title: str, body: str, link: str
) -> None:
    words = TEXTS[topic](payload)

    assert (words.title, words.body, words.link) == (title, body, link)


def test_every_topic_people_hear_of_has_recipients_and_words() -> None:
    assert AWAITING_WORDS.issubset(NOTIFIED_TOPICS)
    assert set(RECIPIENTS) == set(TEXTS) == set(NOTIFIED_TOPICS) - AWAITING_WORDS


def test_two_modules_cannot_both_define_a_topics_messages() -> None:
    leave, payslip = {Topic.LEAVE_DECIDED: "leave"}, {Topic.PAYSLIP_RELEASED: "payslip"}

    assert merged(leave, payslip) == leave | payslip
    with pytest.raises(ValueError, match=r"defined twice for payslip\.released\."):
        merged(leave, payslip, {Topic.PAYSLIP_RELEASED: "again"})


async def test_an_event_without_messages_fails_rather_than_reaching_nobody() -> None:
    event = DomainEvent(topic=Topic.PAYROLL_COMPUTE_REQUESTED, payload={})

    with pytest.raises(LookupError, match=r"payroll\.compute_requested events"):
        await messages_for(None, event)  # type: ignore[arg-type]


async def test_most_events_email_nobody_without_a_user() -> None:
    event = DomainEvent(topic=Topic.LEAVE_DECIDED, payload=LEAVE)

    assert await external_emails_for(None, event) == []  # type: ignore[arg-type]


async def test_an_event_with_candidate_emails_returns_them_whole(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    email = ExternalEmail("asha.verma@mail.example.com", "Your application", "Thank you.")
    seen: list[Any] = []

    async def thank(session: Any, event: DomainEvent) -> list[ExternalEmail]:
        seen.append((session, event.topic))
        return [email]

    monkeypatch.setattr(messages, "EXTERNAL_EMAILS", {Topic.APPLICATION_RECEIVED: thank})
    event = DomainEvent(topic=Topic.APPLICATION_RECEIVED, payload={})
    session: Any = object()

    assert await external_emails_for(session, event) == [email]
    assert seen == [(session, Topic.APPLICATION_RECEIVED)]


class Scalar:
    """A session whose single-value queries all return one value."""

    def __init__(self, value: Any) -> None:
        self.value = value

    async def scalar(self, statement: Any) -> Any:  # noqa: ARG002
        return self.value


ROHAN: Final = Recipient(uuid.uuid4(), "rohan@example.com")


async def remind(
    monkeypatch: pytest.MonkeyPatch, payload: dict[str, Any], run_id: uuid.UUID | None
) -> tuple[list[Recipient], list[str]]:
    """Return the recipients of a reminder, and which rule found them."""
    used: list[str] = []

    async def eligible_finalizers(session: Any, run: uuid.UUID) -> list[Recipient]:  # noqa: ARG001
        used.append(f"finalizers of {run}")
        return [ROHAN]

    async def users_of(session: Any, employee_ids: list[str]) -> list[Recipient]:  # noqa: ARG001
        used.append(f"users of {employee_ids}")
        return [ROHAN]

    monkeypatch.setattr(messages, "eligible_finalizers", eligible_finalizers)
    monkeypatch.setattr(messages, "users_of", users_of)
    session: Any = Scalar(run_id)
    return await RECIPIENTS[Topic.APPROVAL_REMINDER](session, payload), used


async def test_a_payroll_run_reminder_reaches_those_who_may_finalize_the_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run_id = uuid.uuid4()
    payload = {
        "approval_id": str(uuid.uuid4()),
        "subject_type": "payroll_run",
        "approver_id": PRIYA,
    }

    assert await remind(monkeypatch, payload, run_id) == ([ROHAN], [f"finalizers of {run_id}"])
    # The run's approval has gone: nobody is left to remind.
    assert await remind(monkeypatch, payload, None) == ([], [])


async def test_other_reminders_reach_the_approver(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = {
        "approval_id": str(uuid.uuid4()),
        "subject_type": "leave_request",
        "approver_id": PRIYA,
    }

    assert await remind(monkeypatch, payload, None) == ([ROHAN], [f"users of {[PRIYA]}"])


async def test_the_uploader_hears_that_the_version_was_ingested(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[list[Any]] = []

    async def users_by_id(session: Any, user_ids: list[Any]) -> list[Recipient]:  # noqa: ARG001
        asked.append(list(user_ids))
        return [ROHAN]

    monkeypatch.setattr(knowledge_messages, "users_by_id", users_by_id)
    session: Any = None

    assert await RECIPIENTS[Topic.DOCUMENT_INGESTED](session, INGESTED) == [ROHAN]
    assert asked == [[MEERA_USER]]
