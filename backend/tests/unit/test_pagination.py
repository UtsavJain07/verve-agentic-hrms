"""Opaque keyset cursors and splitting a result into a page."""

import base64
import json
import uuid
from datetime import date

import pytest

from verve.core.errors import BadRequest
from verve.core.pagination import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    InvalidCursor,
    Page,
    decode_cursor,
    encode_cursor,
    key_date,
    key_int,
    key_text,
    key_uuid,
    page_of,
)

PERSON = uuid.UUID("01a17678-f166-75f5-a739-2518ee89d877")


def raw_cursor(payload: object) -> str:
    """A cursor holding any JSON, as a client could forge it."""
    return base64.urlsafe_b64encode(json.dumps(payload).encode()).rstrip(b"=").decode()


@pytest.mark.parametrize("number", [-(2**63), 0, 2**63 - 1])
def test_whole_number_keys_take_any_64_bit_value(number: int) -> None:
    cursor = encode_cursor("audit:seq", [number])

    assert decode_cursor(cursor, "audit:seq", [key_int]) == [number]


def test_a_cursor_round_trips_every_kind_of_key() -> None:
    key = ["priya nair", 42, PERSON, date(2026, 10, 26)]
    parsers = [key_text, key_int, key_uuid, key_date]

    cursor = encode_cursor("people:name", key)

    assert decode_cursor(cursor, "people:name", parsers) == key


def test_cursors_are_url_safe_and_unpadded() -> None:
    cursor = encode_cursor("people:name", ["?&=/+ é", PERSON])

    assert cursor.isascii()
    assert not set(cursor) & set("=+/?&")


def test_a_cursor_of_another_listing_is_refused() -> None:
    cursor = encode_cursor("people:name", ["priya nair", PERSON])

    with pytest.raises(InvalidCursor, match="another listing"):
        decode_cursor(cursor, "people:code", [key_text, key_uuid])


@pytest.mark.parametrize(
    "cursor",
    [
        "not a cursor!",
        "%%%%",
        base64.urlsafe_b64encode(b"\xff\xfe not json").decode(),
        raw_cursor(["people:name", ["priya"]]),
        raw_cursor({"k": ["priya", str(PERSON)]}),
        raw_cursor({"l": "people:name"}),
        raw_cursor({"l": "people:name", "k": "priya"}),
        raw_cursor({"l": "people:name", "k": ["priya"]}),
        raw_cursor({"l": "people:name", "k": ["priya", str(PERSON), "extra"]}),
        raw_cursor({"l": "people:name", "k": [7, str(PERSON)]}),
        raw_cursor({"l": "people:name", "k": ["priya", "not-a-uuid"]}),
        raw_cursor({"l": "people:name", "k": ["priya", None]}),
        raw_cursor({"l": "people:name", "k": [["nested"], str(PERSON)]}),
    ],
)
def test_malformed_cursors_are_refused(cursor: str) -> None:
    with pytest.raises(InvalidCursor):
        decode_cursor(cursor, "people:name", [key_text, key_uuid])


# Keys are database BIGINTs: anything outside 64 bits would fail in the query, so it is refused.
@pytest.mark.parametrize("value", [True, 1.5, "7", None, 10**30, 2**63, 2**64 - 1, -(2**63) - 1])
def test_whole_number_keys_refuse_other_values(value: object) -> None:
    cursor = raw_cursor({"l": "audit:seq", "k": [value]})

    with pytest.raises(InvalidCursor):
        decode_cursor(cursor, "audit:seq", [key_int])


@pytest.mark.parametrize("value", ["a\x00b", "\x00", "priya nair\x00"])
def test_text_keys_with_a_nul_character_are_refused(value: str) -> None:
    cursor = raw_cursor({"l": "people:name", "k": [value, str(PERSON)]})

    with pytest.raises(InvalidCursor):
        decode_cursor(cursor, "people:name", [key_text, key_uuid])


@pytest.mark.parametrize("value", ["2026-02-30", "26/10/2026", 20261026, ""])
def test_date_keys_refuse_other_values(value: object) -> None:
    cursor = raw_cursor({"l": "people:join_date", "k": [value, str(PERSON)]})

    with pytest.raises(InvalidCursor):
        decode_cursor(cursor, "people:join_date", [key_date, key_uuid])


def test_an_invalid_cursor_is_a_bad_request_problem() -> None:
    error = InvalidCursor("The cursor is not one this API made.")

    assert isinstance(error, BadRequest)
    assert (error.status, error.slug) == (400, "invalid-cursor")


def test_a_short_result_is_the_last_page() -> None:
    items, cursor = page_of([1, 2, 3], 3, "numbers", lambda n: [n])

    assert items == [1, 2, 3]
    assert cursor is None


def test_one_extra_row_means_a_next_page_after_the_last_item() -> None:
    items, cursor = page_of([1, 2, 3, 4], 3, "numbers", lambda n: [n])

    assert items == [1, 2, 3]
    assert cursor is not None
    assert decode_cursor(cursor, "numbers", [key_int]) == [3]


def test_an_empty_result_has_no_next_page() -> None:
    assert page_of([], DEFAULT_LIMIT, "numbers", lambda n: [n]) == ([], None)


def test_limits_default_to_a_page_of_25_and_stop_at_100() -> None:
    assert (DEFAULT_LIMIT, MAX_LIMIT) == (25, 100)


def test_a_page_serializes_its_items_and_cursor() -> None:
    page = Page[int](items=[1, 2], next_cursor=None)

    assert page.model_dump(mode="json") == {"items": [1, 2], "next_cursor": None}
