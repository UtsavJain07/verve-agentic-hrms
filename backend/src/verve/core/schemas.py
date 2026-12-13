"""Field types shared by the request and response bodies of every module."""

import uuid
from datetime import UTC, datetime
from typing import Annotated, Final

from pydantic import BaseModel, PlainSerializer, StringConstraints, WithJsonSchema


def format_instant(instant: datetime) -> str:
    """Return `instant` in UTC with millisecond precision and a `Z` suffix.

    It is the same shape as JavaScript's `Date.prototype.toISOString()`, such as
    `2026-10-26T04:30:00.000Z`.
    """
    return instant.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


Instant = Annotated[
    datetime,
    PlainSerializer(format_instant, return_type=str, when_used="json"),
    WithJsonSchema({"type": "string", "format": "date-time"}),
]
"""A point in time, sent as `2026-10-26T04:30:00.000Z`."""

# No "@", whitespace or control character in either part, and a dot in the domain.
EMAIL_PATTERN: Final = r"^[^@\s\x00-\x1f\x7f]+@[^@\s\x00-\x1f\x7f]+\.[^@\s\x00-\x1f\x7f]+$"
MAX_EMAIL_LENGTH: Final = 254

Email = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, to_lower=True, max_length=MAX_EMAIL_LENGTH, pattern=EMAIL_PATTERN
    ),
]
"""An email address, trimmed and lower-cased; only its basic shape is checked."""


class UserRef(BaseModel):
    """A user who did something to a record, such as who submitted a payroll run.

    Attributes:
        id: The user's id; equal to the signed-in user's id when it was them.
        name: Their name, from their employee record (their email when they have none).
    """

    id: uuid.UUID
    name: str
