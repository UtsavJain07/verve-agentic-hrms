"""What an important announcement's notification says."""

import uuid
from typing import Final

from verve.modules.comms.messages import RECIPIENTS, TEXTS
from verve.modules.events.models import Topic
from verve.modules.events.service import NOTIFIED_TOPICS

POST: Final = {
    "announcement_id": str(uuid.uuid4()),
    "title": "Health insurance enrolment closes on Friday",
    "audience": "everyone",
    "audience_ids": [],
    "author_id": str(uuid.uuid4()),
    "published_at": "2026-10-26T04:30:00Z",
}


def test_an_important_post_is_announced_with_its_title_and_author() -> None:
    words = TEXTS[Topic.ANNOUNCEMENT_PUBLISHED](POST | {"author_name": "Meera Iyer"})

    assert (words.title, words.body, words.link) == (
        "Important: Health insurance enrolment closes on Friday",
        "Meera Iyer posted an important announcement.",
        "/app/announcements",
    )


def test_a_post_by_someone_without_an_employee_record_is_announced_without_a_name() -> None:
    words = TEXTS[Topic.ANNOUNCEMENT_PUBLISHED](POST | {"author_name": None})

    assert words.body == "An important announcement was posted."


def test_only_announcements_are_this_modules_topic_and_people_hear_of_them() -> None:
    assert set(RECIPIENTS) == set(TEXTS) == {Topic.ANNOUNCEMENT_PUBLISHED}
    assert Topic.ANNOUNCEMENT_PUBLISHED in NOTIFIED_TOPICS
