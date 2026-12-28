"""Cursor pagination: `Page[T]` responses and opaque cursors.

A list endpoint sorts by a key plus the row id, which makes the order total, and returns at most
`limit` items with a `next_cursor`. The cursor is the sort key and id of the last item, encoded
as base64url JSON; the next request continues after it (keyset pagination), so pages stay
correct while rows are added and cost the same however deep the client pages.

Clients treat cursors as opaque strings. A cursor that does not decode, or that was made for
another sort order, is a 400 `invalid-cursor` problem.
"""

import base64
import binascii
import json
import uuid
from collections.abc import Callable, Sequence
from datetime import date
from typing import Annotated, Any, Final

from fastapi import Query
from pydantic import BaseModel

from verve.core.errors import BadRequest
from verve.core.jsontext import compact

DEFAULT_LIMIT: Final = 25
MAX_LIMIT: Final = 100
MAX_CURSOR_LENGTH: Final = 512
# Whole-number sort keys are database BIGINTs.
MIN_KEY_INT: Final = -(2**63)
MAX_KEY_INT: Final = 2**63 - 1


class InvalidCursor(BadRequest):
    """The cursor is malformed or belongs to another listing (400)."""

    slug = "invalid-cursor"
    title = "Invalid cursor"


class Page[ItemT](BaseModel):
    """One page of a list.

    Attributes:
        items: The items on this page, in order.
        next_cursor: Pass it as `cursor` to get the next page; `null` on the last page.
    """

    items: list[ItemT]
    next_cursor: str | None


LimitQuery = Annotated[
    int, Query(ge=1, le=MAX_LIMIT, description="How many items to return (1-100).")
]
CursorQuery = Annotated[
    str | None,
    Query(max_length=MAX_CURSOR_LENGTH, description="The `next_cursor` of the previous page."),
]


type KeyParser = Callable[[object], Any]
"""Turns one value of a decoded cursor back into a sort-key value; raises on a wrong type."""


def key_text(value: object) -> str:
    """Cursor key parser for text values."""
    if not isinstance(value, str):
        raise TypeError("expected a string")
    # PostgreSQL text cannot hold NUL, so no key the database gave holds one. Refused here, it is
    # a bad cursor (400) rather than a value the query cannot use (422).
    if "\x00" in value:
        raise ValueError("expected text without NUL characters")
    return value


def key_int(value: object) -> int:
    """Cursor key parser for whole numbers (64-bit, as the database stores them)."""
    if not isinstance(value, int) or isinstance(value, bool):
        raise TypeError("expected an integer")
    if not MIN_KEY_INT <= value <= MAX_KEY_INT:
        raise ValueError("expected a 64-bit integer")
    return value


def key_uuid(value: object) -> uuid.UUID:
    """Cursor key parser for ids."""
    return uuid.UUID(key_text(value))


def key_date(value: object) -> date:
    """Cursor key parser for dates."""
    return date.fromisoformat(key_text(value))


def encode_cursor(listing: str, key: Sequence[Any]) -> str:
    """Return the cursor that continues `listing` after the row whose sort key is `key`.

    Args:
        listing: Names the listing and its sort order, such as `people:name`.
        key: The sort key of the last row returned: strings, numbers, ids or dates.

    Returns:
        The opaque cursor.
    """
    payload = compact({"l": listing, "k": list(key)}).encode()
    return base64.urlsafe_b64encode(payload).rstrip(b"=").decode()


def decode_cursor(cursor: str, listing: str, parsers: Sequence[KeyParser]) -> list[Any]:
    """Return the sort key inside a cursor made by `encode_cursor` for `listing`.

    Args:
        cursor: The cursor the client sent.
        listing: The listing the cursor must belong to.
        parsers: One parser per sort-key value, such as `(key_text, key_uuid)`.

    Returns:
        The sort key's values, parsed.

    Raises:
        InvalidCursor: If the cursor does not decode, belongs to another listing, or holds
            values of the wrong number or type.
    """
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode()))
    except (binascii.Error, ValueError) as exc:
        raise InvalidCursor("The cursor is not one this API made.") from exc
    if not isinstance(payload, dict) or payload.get("l") != listing:
        raise InvalidCursor("The cursor belongs to another listing or sort order.")
    key = payload.get("k")
    if not isinstance(key, list) or len(key) != len(parsers):
        raise InvalidCursor("The cursor is not one this API made.")
    try:
        return [parse(value) for parse, value in zip(parsers, key, strict=True)]
    except (TypeError, ValueError) as exc:
        raise InvalidCursor("The cursor is not one this API made.") from exc


def page_of[ItemT](
    rows: Sequence[ItemT], limit: int, listing: str, key_of: Callable[[ItemT], Sequence[Any]]
) -> tuple[list[ItemT], str | None]:
    """Split a query result fetched with `limit + 1` rows into a page and its next cursor.

    Args:
        rows: Up to `limit + 1` rows in order; one extra row means there is a next page.
        limit: The page size.
        listing: The listing name, as given to `encode_cursor`.
        key_of: A function returning the sort key of a row.

    Returns:
        The rows of this page, and the cursor of the next page or `None`.
    """
    items = list(rows[:limit])
    if len(rows) <= limit or not items:
        return items, None
    return items, encode_cursor(listing, key_of(items[-1]))
