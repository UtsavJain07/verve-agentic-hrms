"""Calendar entries for interview invites, as iCalendar text (RFC 5545).

The candidate's invite email ends with this block, and a cancellation's with one that cancels
it; nothing is sent, since the email outbox is a demo. The entry's `UID` stays the interview's
for good, and its `SEQUENCE` is the interview's version less one, so a calendar that imports a
later email replaces the earlier entry. Lines end with CRLF and are folded at 75 octets, and
text values are escaped, as the RFC asks.
"""

import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

CRLF: Final = "\r\n"
MAX_OCTETS: Final = 75
PRODUCT: Final = "-//Verve//Recruiting//EN"
NEWLINES: Final = re.compile(r"\r\n|\r|\n")
CONTROL: Final = re.compile(r"[\x00-\x1f\x7f]")
# Characters that end a parameter value unless it is quoted.
PARAM_SPECIALS: Final = frozenset(":;,")


@dataclass(frozen=True, slots=True)
class Invite:
    """What a calendar entry for an interview says.

    Attributes:
        interview_id: The interview; the entry's `UID` is made from it.
        sequence: The interview's version less one; it rises with every change.
        cancelled: Whether the entry cancels the interview (`METHOD:CANCEL`).
        starts_at: When it starts; timezone-aware.
        ends_at: When it ends; timezone-aware and after `starts_at`.
        stamp: When the entry was made; timezone-aware.
        summary: One line, such as `Interview for Senior Backend Engineer at Azulejo Labs`.
        location: The video link, or the office's name and city.
        organizer_name: Who scheduled the interview.
        organizer_email: Their address.
        attendee_name: The candidate.
        attendee_email: The candidate's address.
    """

    interview_id: uuid.UUID
    sequence: int
    cancelled: bool
    starts_at: datetime
    ends_at: datetime
    stamp: datetime
    summary: str
    location: str
    organizer_name: str
    organizer_email: str
    attendee_name: str
    attendee_email: str


def calendar_text(invite: Invite) -> str:
    """Return the entry as iCalendar text, every line ended with CRLF.

    Raises:
        ValueError: If a time has no timezone, or the interview does not end after it starts.
    """
    starts, ends, stamp = (
        utc_stamp(invite.starts_at),
        utc_stamp(invite.ends_at),
        utc_stamp(invite.stamp),
    )
    if invite.ends_at <= invite.starts_at:
        raise ValueError("an interview ends after it starts")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:{PRODUCT}",
        "CALSCALE:GREGORIAN",
        f"METHOD:{'CANCEL' if invite.cancelled else 'REQUEST'}",
        "BEGIN:VEVENT",
        f"UID:{invite.interview_id}@example.com",
        f"SEQUENCE:{invite.sequence}",
        f"DTSTAMP:{stamp}",
        f"DTSTART:{starts}",
        f"DTEND:{ends}",
        f"SUMMARY:{escape_text(invite.summary)}",
        f"LOCATION:{escape_text(invite.location)}",
        f"ORGANIZER;CN={param_value(invite.organizer_name)}:mailto:{invite.organizer_email}",
        f"ATTENDEE;CN={param_value(invite.attendee_name)};ROLE=REQ-PARTICIPANT;"
        f"PARTSTAT=NEEDS-ACTION;RSVP=TRUE:mailto:{invite.attendee_email}",
        f"STATUS:{'CANCELLED' if invite.cancelled else 'CONFIRMED'}",
        "END:VEVENT",
        "END:VCALENDAR",
    ]
    return "".join(fold(line) + CRLF for line in lines)


def utc_stamp(instant: datetime) -> str:
    """Return a time in UTC as iCalendar writes it, such as `20261026T043000Z`.

    Raises:
        ValueError: If the time has no timezone.
    """
    if instant.tzinfo is None or instant.utcoffset() is None:
        raise ValueError("a calendar time needs a timezone")
    return instant.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def escape_text(value: str) -> str:
    """Return a text value escaped as RFC 5545 asks: backslashes, `;`, `,` and newlines."""
    escaped = value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
    return NEWLINES.sub("\\\\n", escaped)


def param_value(value: str) -> str:
    """Return a parameter value, such as a name, quoted when it holds `:`, `;` or `,`.

    A double quote cannot appear in a parameter value at all, so it is dropped, with any
    control character.
    """
    clean = CONTROL.sub("", value.replace('"', ""))
    return f'"{clean}"' if PARAM_SPECIALS & set(clean) else clean


def fold(line: str) -> str:
    """Return a content line folded at 75 octets: CRLF and a space before each continuation.

    A continuation's leading space counts toward its 75 octets, and a character's UTF-8 bytes
    are never split across lines.
    """
    parts = []
    current = ""
    limit = MAX_OCTETS
    for char in line:
        if len((current + char).encode()) > limit:
            parts.append(current)
            current = ""
            limit = MAX_OCTETS - 1
        current += char
    parts.append(current)
    return (CRLF + " ").join(parts)
