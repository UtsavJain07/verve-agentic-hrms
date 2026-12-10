"""Cursors: any sort key survives the round trip, and no client input breaks decoding."""

import base64
import contextlib
import json
from typing import Any

from hypothesis import given
from hypothesis import strategies as st

from verve.core.pagination import (
    InvalidCursor,
    KeyParser,
    decode_cursor,
    encode_cursor,
    key_date,
    key_int,
    key_text,
    key_uuid,
)

# Sort keys come from the database: valid Unicode text without NUL (which PostgreSQL text cannot
# hold), 64-bit integers, ids and dates.
TEXT = st.text(alphabet=st.characters(exclude_categories=["Cs"]))
KEY_TEXT = st.text(alphabet=st.characters(exclude_categories=["Cs"], exclude_characters="\x00"))
KEYS: dict[KeyParser, st.SearchStrategy[Any]] = {
    key_text: KEY_TEXT,
    key_int: st.integers(min_value=-(2**63), max_value=2**63 - 1),
    key_uuid: st.uuids(),
    key_date: st.dates(),
}
PARSERS = st.lists(st.sampled_from(list(KEYS)), min_size=1, max_size=4)
JSON = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats(allow_nan=False) | TEXT,
    lambda children: st.lists(children) | st.dictionaries(TEXT, children),
    max_leaves=10,
)


def decodes_or_refuses(cursor: str, listing: str, parsers: list[KeyParser]) -> None:
    # Refusing is fine; any other exception would be a 500 for the client.
    with contextlib.suppress(InvalidCursor):
        decode_cursor(cursor, listing, parsers)


@given(st.data(), TEXT, PARSERS)
def test_any_sort_key_round_trips(
    data: st.DataObject, listing: str, parsers: list[KeyParser]
) -> None:
    key = [data.draw(KEYS[parse]) for parse in parsers]

    assert decode_cursor(encode_cursor(listing, key), listing, parsers) == key


@given(st.text(), PARSERS)
def test_any_text_as_a_cursor_decodes_or_is_refused(cursor: str, parsers: list[KeyParser]) -> None:
    decodes_or_refuses(cursor, "people:name", parsers)


@given(st.binary(), PARSERS)
def test_any_bytes_in_a_cursor_decode_or_are_refused(raw: bytes, parsers: list[KeyParser]) -> None:
    decodes_or_refuses(base64.urlsafe_b64encode(raw).decode(), "people:name", parsers)


@given(JSON, PARSERS)
def test_any_forged_payload_decodes_or_is_refused(payload: Any, parsers: list[KeyParser]) -> None:
    for forged in (payload, {"l": "people:name", "k": payload}):
        cursor = base64.urlsafe_b64encode(json.dumps(forged).encode()).decode()
        decodes_or_refuses(cursor, "people:name", parsers)
