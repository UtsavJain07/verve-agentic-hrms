"""Calendar entries of interview invites: the exact text, escaping, folding and times."""

import uuid
from datetime import UTC, datetime, timedelta, timezone

import pytest

from verve.modules.recruiting.invites import (
    Invite,
    calendar_text,
    escape_text,
    fold,
    param_value,
    utc_stamp,
)

IST = timezone(timedelta(hours=5, minutes=30))
INTERVIEW = uuid.UUID("01900000-0000-7000-8000-0000000000aa")


def invite(**changes: object) -> Invite:
    values: dict[str, object] = {
        "interview_id": INTERVIEW,
        "sequence": 0,
        "cancelled": False,
        "starts_at": datetime(2026, 10, 27, 10, 0, tzinfo=IST),
        "ends_at": datetime(2026, 10, 27, 11, 0, tzinfo=IST),
        "stamp": datetime(2026, 10, 26, 4, 30, tzinfo=UTC),
        "summary": "Interview for Senior Backend Engineer at Azulejo Labs",
        "location": "https://meet.example.com/probe",
        "organizer_name": "Arjun Mehta",
        "organizer_email": "arjun.mehta@example.com",
        "attendee_name": "Ada Probe",
        "attendee_email": "ada.probe@example.com",
    }
    return Invite(**(values | changes))  # type: ignore[arg-type]


def test_a_request_is_exactly_this_text() -> None:
    assert calendar_text(invite()) == (
        "BEGIN:VCALENDAR\r\n"
        "VERSION:2.0\r\n"
        "PRODID:-//Verve//Recruiting//EN\r\n"
        "CALSCALE:GREGORIAN\r\n"
        "METHOD:REQUEST\r\n"
        "BEGIN:VEVENT\r\n"
        f"UID:{INTERVIEW}@example.com\r\n"
        "SEQUENCE:0\r\n"
        "DTSTAMP:20261026T043000Z\r\n"
        "DTSTART:20261027T043000Z\r\n"
        "DTEND:20261027T053000Z\r\n"
        "SUMMARY:Interview for Senior Backend Engineer at Azulejo Labs\r\n"
        "LOCATION:https://meet.example.com/probe\r\n"
        "ORGANIZER;CN=Arjun Mehta:mailto:arjun.mehta@example.com\r\n"
        "ATTENDEE;CN=Ada Probe;ROLE=REQ-PARTICIPANT;PARTSTAT=NEEDS-ACTION;RSVP=TRUE:\r\n"
        " mailto:ada.probe@example.com\r\n"
        "STATUS:CONFIRMED\r\n"
        "END:VEVENT\r\n"
        "END:VCALENDAR\r\n"
    )


def test_a_cancellation_cancels_the_same_entry_with_a_higher_sequence() -> None:
    text = calendar_text(invite(cancelled=True, sequence=3))

    assert "METHOD:CANCEL\r\n" in text
    assert "STATUS:CANCELLED\r\n" in text
    assert "SEQUENCE:3\r\n" in text
    assert f"UID:{INTERVIEW}@example.com\r\n" in text


def test_text_values_escape_backslashes_separators_and_newlines() -> None:
    assert escape_text("a\\b; c, d\ne\r\nf") == "a\\\\b\\; c\\, d\\ne\\nf"
    assert "LOCATION:Hall 2\\, Pune\\; first floor\r\n" in calendar_text(
        invite(location="Hall 2, Pune; first floor")
    )


def test_a_name_with_separators_is_quoted_and_loses_its_double_quotes() -> None:
    assert param_value("Ada Probe") == "Ada Probe"
    assert param_value("Probe, Ada") == '"Probe, Ada"'
    assert param_value('Ada "the" Probe') == "Ada the Probe"
    assert param_value("Ada\x07 Probe") == "Ada Probe"


def test_long_lines_fold_at_75_octets_and_unfold_to_the_original() -> None:
    line = "LOCATION:" + "x" * 200

    folded = fold(line)

    assert all(len(part.encode()) <= 75 for part in folded.split("\r\n"))
    assert folded.replace("\r\n ", "") == line


def test_folding_never_splits_a_character() -> None:
    line = "SUMMARY:" + "é₹" * 60

    folded = fold(line)

    parts = folded.split("\r\n")
    assert all(len(part.encode()) <= 75 for part in parts)
    assert all(part.encode().decode() == part for part in parts)
    assert folded.replace("\r\n ", "") == line


def test_every_line_ends_with_crlf() -> None:
    text = calendar_text(invite(location="Office " * 30))

    assert text.endswith("\r\n")
    assert "\n" not in text.replace("\r\n", "")


def test_times_are_written_in_utc() -> None:
    assert utc_stamp(datetime(2026, 10, 27, 0, 15, tzinfo=IST)) == "20261026T184500Z"


@pytest.mark.parametrize(
    "changes",
    [
        {"starts_at": datetime(2026, 10, 27, 10, 0)},  # noqa: DTZ001 - a naive time, refused
        {"ends_at": datetime(2026, 10, 27, 10, 0, tzinfo=IST)},
        {"ends_at": datetime(2026, 10, 27, 9, 0, tzinfo=IST)},
    ],
)
def test_naive_times_and_empty_slots_are_refused(changes: dict[str, object]) -> None:
    with pytest.raises(ValueError, match=r"timezone|ends after"):
        calendar_text(invite(**changes))
