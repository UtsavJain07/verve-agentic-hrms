"""Dates the assistant's prompts and its fake model agree on: the calendar and date phrases."""

from datetime import date
from typing import Final

import pytest

from testkit.copilot import J7_MESSAGE
from verve.ai.text.dates import (
    CALENDAR_DAYS,
    DateRange,
    calendar_block,
    day_label,
    parse_day_label,
    resolve_phrase,
)

# The evals' anchor, a Monday.
MONDAY: Final = date(2026, 10, 26)


def days(start: str, end: str | None = None) -> DateRange:
    return DateRange(date.fromisoformat(start), date.fromisoformat(end or start))


@pytest.mark.parametrize(
    ("phrase", "expected"),
    [
        (J7_MESSAGE, days("2026-10-29", "2026-10-30")),
        ("apply casual leave next Thu-Fri", days("2026-10-29", "2026-10-30")),
        ("Thursday to Friday", days("2026-10-29", "2026-10-30")),
        ("thu to mon", days("2026-10-29", "2026-11-02")),
        ("who is out next week", days("2026-11-02", "2026-11-06")),
        ("this week", days("2026-10-26", "2026-10-30")),
        ("last week", days("2026-10-19", "2026-10-23")),
        ("tomorrow", days("2026-10-27")),
        ("the day after tomorrow", days("2026-10-28")),
        ("yesterday", days("2026-10-25")),
        ("today", days("2026-10-26")),
        ("on Thursday", days("2026-10-29")),
        ("monday", days("2026-11-02")),
        ("next monday", days("2026-11-02")),
        ("this monday", days("2026-10-26")),
        ("last friday", days("2026-10-23")),
        ("last monday", days("2026-10-19")),
        ("next sat", days("2026-10-31")),
        ("29 Oct", days("2026-10-29")),
        ("29-30 Oct", days("2026-10-29", "2026-10-30")),
        ("29 Oct to 2 Nov 2026", days("2026-10-29", "2026-11-02")),
        ("Oct 29-30", days("2026-10-29", "2026-10-30")),
        ("Thursday 29 October to Friday 30 October 2026", days("2026-10-29", "2026-10-30")),
        ("2026-10-29", days("2026-10-29")),
        ("2026-10-29 to 2026-10-30", days("2026-10-29", "2026-10-30")),
        ("5 Jan", days("2027-01-05")),
    ],
)
def test_phrases_resolve_from_the_anchor(phrase: str, expected: DateRange) -> None:
    assert resolve_phrase(phrase, MONDAY) == expected


@pytest.mark.parametrize(
    "phrase", ["I sat down", "May I take leave", "sat", "10 days", "30 feb", "no date here"]
)
def test_text_without_a_date_resolves_to_none(phrase: str) -> None:
    assert resolve_phrase(phrase, MONDAY) is None


def test_the_first_phrase_wins() -> None:
    assert resolve_phrase("tomorrow or next week", MONDAY) == days("2026-10-27")


def test_next_weekday_is_the_first_after_today() -> None:
    thursday = date(2026, 10, 29)

    assert resolve_phrase("next thursday", thursday) == days("2026-11-05")
    assert resolve_phrase("this thursday", thursday) == days("2026-10-29")


def test_the_calendar_lists_fourteen_days_from_today() -> None:
    holidays = {date(2026, 11, 1): "Kannada Rajyotsava"}

    lines = calendar_block(MONDAY, holidays).splitlines()

    assert len(lines) == CALENDAR_DAYS
    assert lines[0] == "Mon 26 Oct 2026 · working"
    assert lines[3] == "Thu 29 Oct 2026 · working"
    assert lines[5] == "Sat 31 Oct 2026 · weekend"
    assert lines[6] == "Sun 1 Nov 2026 · holiday: Kannada Rajyotsava"


def test_day_labels_read_back() -> None:
    thursday = date(2026, 10, 29)

    assert parse_day_label(day_label(thursday)) == thursday
    assert parse_day_label("Fri 29 Oct 2026") is None
    assert parse_day_label("29 Oct 2026") is None
    assert parse_day_label("Thu 29 Foo 2026") is None
